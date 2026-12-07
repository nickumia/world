#!/usr/bin/env python3
"""Local stand-in for the tools API, for testing before a deploy.

Runs the real lambdas on http://localhost:5000:
  /signup, /talks           infra/email-query/email_query.py (talk sign-ups)
  everything else           infra/lifegrowth/lambda_function.py
with two swaps:
  - S3 is a local folder (.dev-data/ by default): each key is a file.
    The talk sign-up tables are one file there, email-query.json.
    nutrition_knowledge.json falls back to build/ (made by `npm run nutrition`).
  - Google sign-in is skipped. This only ever runs on your machine.

Nothing here touches AWS. Usually started by `npm run dev:local`.
    python3 scripts/dev-api.py [--port 5000] [--data .dev-data]
"""
import argparse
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
    def __init__(self, code):
        super().__init__(code)
        self.response = {'Error': {'Code': code}}


# The lambda imports boto3 at load time; it isn't needed locally.
try:
    import boto3  # noqa: F401
    from botocore.exceptions import ClientError  # noqa: F811
except ImportError:
    sys.modules['boto3'] = types.SimpleNamespace(client=lambda *a, **k: None)
    sys.modules['botocore'] = types.ModuleType('botocore')
    sys.modules['botocore.exceptions'] = types.SimpleNamespace(ClientError=ClientError)


class LocalS3:
    def __init__(self, folder):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def get_object(self, Bucket, Key):
        path = self.folder / Key
        if not path.exists() and Key == 'nutrition_knowledge.json':
            path = ROOT / 'build' / Key
        if not path.exists():
            raise ClientError('NoSuchKey')
        return {'Body': types.SimpleNamespace(read=path.read_bytes)}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        (self.folder / Key).write_text(Body if isinstance(Body, str) else Body.decode())


class LocalTalkStore:
    """email_query.DynamoStore, kept in one JSON file. Same answers, no AWS."""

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
            self._save(data)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--port', type=int, default=5000)
    ap.add_argument('--data', default=str(ROOT / '.dev-data'))
    args = ap.parse_args()

    os.environ.setdefault('S3_BUCKET_NAME', 'local')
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
            lf.authenticate = lambda event: None
            loaded.update(mtime=mtime, module=lf)
        return loaded['module']

    os.environ.setdefault('TICKET_SECRET', 'local-dev-only')
    sys.path.insert(0, str(ROOT / 'infra' / 'email-query'))
    talk_source = ROOT / 'infra' / 'email-query' / 'email_query.py'
    talk_store = LocalTalkStore(Path(args.data) / 'email-query.json')
    talk_loaded = {'mtime': None, 'module': None}

    def talk_module():
        """The email-query lambda, reloaded whenever it changes."""
        mtime = talk_source.stat().st_mtime
        if mtime != talk_loaded['mtime']:
            import importlib
            import email_query
            eq = importlib.reload(email_query) if talk_loaded['module'] else email_query
            eq.store = talk_store
            eq.authenticate = lambda event: None
            talk_loaded.update(mtime=mtime, module=eq)
        return talk_loaded['module']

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
            self._send(lambda_module().lambda_handler(event, None))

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

    print(f'[dev-api] lambda on http://localhost:{args.port}, data in {args.data}', flush=True)
    ThreadingHTTPServer(('127.0.0.1', args.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
