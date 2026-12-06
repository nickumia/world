#!/usr/bin/env python3
"""Local stand-in for the tools API, for testing before a deploy.

Runs the real lambda (infra/lifegrowth/lambda_function.py) on
http://localhost:5000, with two swaps:
  - S3 is a local folder (.dev-data/ by default): each key is a file.
    nutrition_knowledge.json falls back to build/ (made by `npm run nutrition`).
  - Google sign-in is skipped. This only ever runs on your machine.

Nothing here touches AWS. Usually started by `npm run dev:local`.
    python3 scripts/dev-api.py [--port 5000] [--data .dev-data]
"""
import argparse
import json
import os
import sys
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

    class Handler(BaseHTTPRequestHandler):
        def _run(self):
            url = urlparse(self.path)
            length = int(self.headers.get('Content-Length') or 0)
            event = {
                'httpMethod': self.command,
                'path': url.path,
                'resource': url.path,
                'headers': dict(self.headers),
                'queryStringParameters': {k: v[-1] for k, v in parse_qs(url.query).items()} or None,
                'body': self.rfile.read(length).decode() if length else None,
            }
            res = lambda_module().lambda_handler(event, None)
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
