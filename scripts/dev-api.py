#!/usr/bin/env python3
"""Local stand-in for the tools API, for testing before a deploy.

Runs the real lambdas on http://localhost:5000:
  /signup, /talks           Passaround's lambda, node_modules/passaround/api/passaround.py
  /billing/...              infra/billing/billing.py (tool requests and paying),
                            only with STRIPE_SANDBOX_KEY set: see scripts/dev_billing.py
  everything else           infra/lifegrowth/lambda_function.py
with two swaps:
  - S3 is a local folder (.dev-data/ by default): each key is a file.
    The talk sign-up tables are one file there, email-query.json.
    nutrition_knowledge.json falls back to build/ (made by `npm run nutrition`).
  - Google sign-in is skipped: you're the owner (owner@local). With
    --as EMAIL you're that invited person instead, as listed in
    .dev-data/members.json (the local members table), e.g.
        [{"email": "mom@local", "name": "Mom", "tools": ["nutrition", "checklist"]}]
    This only ever runs on your machine.

Each person's files sit under .dev-data/users/<id>/, as in the bucket.
Nothing here touches AWS. Usually started by `npm run dev:local`
(arguments pass through: npm run dev:local -- --as mom@local).
    python3 scripts/dev-api.py [--port 5000] [--data .dev-data] [--as EMAIL] [--now ISO]
--now sets the talks API's clock (it runs on from there), so sample talks
stay open or closed the same way on every run; scripts/screenshots.mjs uses it.
"""
import argparse
import base64
import datetime
import hashlib
import json
import os
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent


class ClientError(Exception):
    def __init__(self, error_response, operation_name='local'):
        if isinstance(error_response, str):
            error_response = {'Error': {'Code': error_response}}
        super().__init__(error_response['Error']['Code'])
        self.response = error_response


# The lambda imports boto3 at load time; it isn't needed locally.
try:
    import boto3  # noqa: F401
    from botocore.exceptions import ClientError  # noqa: F811
except ImportError:
    sys.modules['boto3'] = types.SimpleNamespace(client=lambda *a, **k: None, resource=lambda *a, **k: None,
                                                 __version__='local')
    sys.modules['botocore'] = types.ModuleType('botocore')
    sys.modules['botocore.exceptions'] = types.SimpleNamespace(ClientError=ClientError)


class LocalS3:
    def __init__(self, folder):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def _path(self, key):
        path = (self.folder / key).resolve()
        if self.folder.resolve() not in path.parents:
            raise ClientError({'Error': {'Code': 'InvalidKey'}}, 'Object')
        return path

    @staticmethod
    def _etag(data):
        return '"' + hashlib.md5(data).hexdigest() + '"'

    def get_object(self, Bucket, Key):
        path = self._path(Key)
        if not path.exists() and Key == 'nutrition_knowledge.json':
            path = ROOT / 'build' / Key
        if not path.exists():
            raise ClientError({'Error': {'Code': 'NoSuchKey'}}, 'GetObject')
        data = path.read_bytes()
        return {'Body': types.SimpleNamespace(read=lambda: data), 'ETag': self._etag(data)}

    def put_object(self, Bucket, Key, Body, ContentType=None, IfMatch=None, IfNoneMatch=None):
        # Same conditional writes as S3, so per-person saves behave as live.
        path = self._path(Key)
        if IfNoneMatch == '*' and path.exists():
            raise ClientError({'Error': {'Code': 'PreconditionFailed'}, 'ResponseMetadata': {'HTTPStatusCode': 412}}, 'PutObject')
        if IfMatch is not None and (not path.exists() or self._etag(path.read_bytes()) != IfMatch):
            raise ClientError({'Error': {'Code': 'PreconditionFailed'}, 'ResponseMetadata': {'HTTPStatusCode': 412}}, 'PutObject')
        data = Body.encode() if isinstance(Body, str) else Body
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {'ETag': self._etag(data)}

    def delete_object(self, Bucket, Key):
        self._path(Key).unlink(missing_ok=True)
        return {}


class LocalMembers:
    """The members table (DynamoDB) as .dev-data/members.json: a list of items."""
    def __init__(self, path):
        self.path = path

    def _items(self):
        return json.loads(self.path.read_text()) if self.path.exists() else []

    def get_item(self, Key, **_):
        item = next((i for i in self._items() if i['email'].lower() == Key['email']), None)
        return {'Item': item} if item else {}

    def update_item(self, **_):
        return {}

    def scan(self, **_):
        return {'Items': self._items()}


class LocalTalkStore:
    """passaround.DynamoStore, kept in one JSON file. Same answers, no AWS."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def _load(self):
        return json.loads(self.path.read_text()) if self.path.exists() else {'talks': {}, 'signups': {}}

    def _save(self, data):
        self.path.write_text(json.dumps(data, indent=1))

    def get_talk(self, slug):
        return self._load()['talks'].get(slug)

    def list_talks(self):
        return list(self._load()['talks'].values())

    def create_talk(self, talk):
        with self.lock:
            data = self._load()
            if talk['slug'] in data['talks']:
                return False
            data['talks'][talk['slug']] = dict(talk, count=0)
            self._save(data)
            return True

    def update_talk(self, slug, fields):
        with self.lock:
            data = self._load()
            if slug not in data['talks']:
                return False
            data['talks'][slug].update(fields)
            self._save(data)
            return True

    def add_signup(self, slug, email, name, now):
        with self.lock:
            data = self._load()
            rows = data['signups'].setdefault(slug, {})
            if email in rows:
                return 'duplicate'
            t = data['talks'].get(slug)
            if not t or not t['open'] or t['closes_at'] <= now or t['count'] >= t['cap']:
                return 'refused'
            rows[email] = {'email': email, 'name': name, 'created_at': now}
            t['count'] += 1
            self._save(data)
            return 'added'

    def list_signups(self, slug):
        return list(self._load()['signups'].get(slug, {}).values())

    def delete_talk(self, slug):
        with self.lock:
            data = self._load()
            data['talks'].pop(slug, None)
            data['signups'].pop(slug, None)
            data.get('logos', {}).pop(slug, None)
            self._save(data)

    def get_logo(self, slug):
        logo = self._load().get('logos', {}).get(slug)
        return base64.b64decode(logo) if logo else None

    def set_logo(self, slug, image):
        with self.lock:
            data = self._load()
            data.setdefault('logos', {})[slug] = base64.b64encode(image).decode()
            self._save(data)

    def delete_logo(self, slug):
        with self.lock:
            data = self._load()
            data.get('logos', {}).pop(slug, None)
            self._save(data)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--port', type=int, default=5000)
    ap.add_argument('--data', default=str(ROOT / '.dev-data'))
    ap.add_argument('--as', dest='as_email', metavar='EMAIL',
                    help='act as this invited person (from members.json) instead of the owner')
    ap.add_argument('--now', metavar='ISO',
                    help="start the talks API's clock here, e.g. 2027-03-15T14:00:00Z")
    args = ap.parse_args()
    clock_shift = 0.0
    if args.now:
        import time as _time
        start = datetime.datetime.fromisoformat(args.now.replace('Z', '+00:00'))
        if start.tzinfo is None:
            sys.exit('[dev-api] --now needs a time zone, e.g. 2027-03-15T14:00:00Z')
        clock_shift = start.timestamp() - _time.time()

    os.environ.setdefault('S3_BUCKET_NAME', 'local')
    os.environ.setdefault('OWNER_EMAILS', 'owner@local')
    members = LocalMembers(Path(args.data) / 'members.json')
    if args.as_email:
        found = members.get_item(Key={'email': args.as_email.lower()}).get('Item')
        if not found:
            sys.exit(f'[dev-api] {args.as_email} is not in {members.path}')
        sub = 'dev-' + hashlib.sha256(found['email'].lower().encode()).hexdigest()[:10]
        dev_user = {'email': found['email'].lower(), 'sub': sub, 'name': found.get('name', ''),
                    'role': 'member', 'tools': found.get('tools') or []}
    else:
        dev_user = {'email': 'owner@local', 'sub': 'dev', 'name': 'Owner', 'role': 'owner', 'tools': None}

    def current_tools():
        """A member's tools as members.json has them now, like the real site reads
        the members table on every request, so a payment or a revoke shows at once."""
        found = members.get_item(Key={'email': dev_user['email']}).get('Item') or {}
        return found.get('tools') or []
    sys.path.insert(0, str(ROOT / 'infra' / 'lifegrowth'))
    source = ROOT / 'infra' / 'lifegrowth' / 'lambda_function.py'
    storage = LocalS3(Path(args.data))
    loaded = {'mtime': None, 'module': None}

    def lambda_module():
        """The lambda, reloaded whenever lambda_function.py changes."""
        mtime = source.stat().st_mtime
        if mtime != loaded['mtime']:
            import importlib
            import lambda_function
            lf = importlib.reload(lambda_function) if loaded['module'] else lambda_function
            lf.s3 = storage
            lf._users_table = members
            if dev_user['role'] == 'owner':
                lf.authenticate = lambda event, lf=lf: ({**dev_user, 'tools': list(lf.TOOLS)}, None)
            else:
                lf.authenticate = lambda event, lf=lf: (
                    {**dev_user, 'tools': [t for t in current_tools() if t in lf.TOOLS]}, None)
            loaded.update(mtime=mtime, module=lf)
        return loaded['module']

    os.environ.setdefault('TICKET_SECRET', 'local-dev-only')
    # Passaround's lambda, from its package (npm install), with this site's settings.
    os.environ.setdefault('MEMBER_TOOL', 'talks')
    sys.path.insert(0, str(ROOT / 'node_modules' / 'passaround' / 'api'))
    talk_source = ROOT / 'node_modules' / 'passaround' / 'api' / 'passaround.py'
    talk_store = LocalTalkStore(Path(args.data) / 'email-query.json')
    talk_loaded = {'mtime': None, 'module': None}

    def talk_module():
        """The Passaround lambda, reloaded whenever it changes."""
        mtime = talk_source.stat().st_mtime
        if mtime != talk_loaded['mtime']:
            import importlib
            import passaround
            eq = importlib.reload(passaround) if talk_loaded['module'] else passaround
            eq.store = talk_store
            if clock_shift:
                import time as _time
                eq.time = types.SimpleNamespace(time=lambda: _time.time() + clock_shift, sleep=_time.sleep,
                                                gmtime=lambda: _time.gmtime(_time.time() + clock_shift),
                                                strftime=_time.strftime)
            # The same person as the tools; a member needs "talks" in their tools (#229).
            talk_user = {'email': dev_user['email'], 'sub': dev_user['sub'], 'role': dev_user['role']}
            def talk_auth(event):
                if dev_user['role'] == 'owner' or 'talks' in current_tools():
                    return dict(talk_user), None
                return None, (403, 'This account cannot use talks', False, dict(talk_user))
            eq.authenticate = talk_auth
            talk_loaded.update(mtime=mtime, module=eq)
        return talk_loaded['module']

    # Billing never takes the rest of the preview down: if it can't start,
    # the tools still run and /billing/... answers with the reason.
    import dev_billing
    billing_off = 'Billing is off: set STRIPE_SANDBOX_KEY and restart (infra/billing/README.md)'
    try:
        billing_handler = dev_billing.start(Path(args.data), args.port, owner=dev_user['role'] == 'owner',
                                            email=dev_user['email'])
    except BaseException as e:
        if isinstance(e, KeyboardInterrupt):
            raise
        reason = str(e) if isinstance(e, SystemExit) else f'{type(e).__name__}: {e}'
        print(f'[billing] could not start, so it is off: {reason}', flush=True)
        billing_handler, billing_off = None, f'Billing could not start: {reason}'

    # API Gateway adds these live (cors_configuration); locally we do.
    talk_cors = {
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Headers': 'Content-Type,Authorization',
        'Access-Control-Allow-Methods': 'GET,POST,OPTIONS',
    }

    class Handler(BaseHTTPRequestHandler):
        def _run(self):
            url = urlparse(self.path)
            length = int(self.headers.get('Content-Length') or 0)
            if url.path == dev_billing.PREFIX or url.path.startswith(dev_billing.PREFIX + '/'):
                if not billing_handler:
                    return self._send({'statusCode': 503, 'headers': {**talk_cors, 'Content-Type': 'application/json'},
                                       'body': json.dumps({'error': billing_off})})
                event = {
                    'rawPath': url.path[len(dev_billing.PREFIX):] or '/',
                    'requestContext': {'http': {'method': self.command}},
                    'headers': {k.lower(): v for k, v in self.headers.items()},
                    'queryStringParameters': {k: v[-1] for k, v in parse_qs(url.query).items()} or None,
                    'body': self.rfile.read(length).decode() if length else None,
                }
                try:
                    res = billing_handler(event, None)
                except Exception as e:
                    print(f'[billing] {self.command} {url.path} failed: {type(e).__name__}: {e}', flush=True)
                    res = {'statusCode': 500, 'headers': {'Content-Type': 'application/json'}, 'body': json.dumps({'error': f'Billing failed: {type(e).__name__}: {e}'})}
                res['headers'] = {**(res.get('headers') or {}), **talk_cors}
                return self._send(res)
            if url.path.rstrip('/') in ('/signup', '/talks'):
                event = {
                    'rawPath': url.path,
                    'requestContext': {'http': {'method': self.command}},
                    'headers': {k.lower(): v for k, v in self.headers.items()},
                    'queryStringParameters': {k: v[-1] for k, v in parse_qs(url.query).items()} or None,
                    'body': self.rfile.read(length).decode() if length else None,
                }
                res = talk_module().lambda_handler(event, None)
                res['headers'] = {**(res.get('headers') or {}), **talk_cors}
                return self._send(res)
            event = {
                'httpMethod': self.command,
                'path': url.path,
                'resource': url.path,
                'headers': dict(self.headers),
                'queryStringParameters': {k: v[-1] for k, v in parse_qs(url.query).items()} or None,
                'body': self.rfile.read(length).decode() if length else None,
            }
            res = lambda_module().lambda_handler(event, None)
            # Live, only setsunaya.com's pages may read the tools API (the
            # lambda's CORS_ORIGINS). Here, also pages on this machine, on
            # any port, since Astro picks the next free one.
            origin = self.headers.get('Origin') or ''
            if urlparse(origin).hostname in ('localhost', '127.0.0.1'):
                res['headers'] = {**(res.get('headers') or {}), 'Access-Control-Allow-Origin': origin}
            self._send(res)

        def _send(self, res):
            body = (res.get('body') or '').encode()
            self.send_response(res['statusCode'])
            for k, v in (res.get('headers') or {}).items():
                self.send_header(k, v)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_OPTIONS = _run

        def log_message(self, fmt, *a):
            sys.stderr.write('[dev-api] ' + (fmt % a) + '\n')

    print(f'[dev-api] lambda on http://localhost:{args.port}, data in {args.data}, signed in as {dev_user["email"]}', flush=True)
    ThreadingHTTPServer(('127.0.0.1', args.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
