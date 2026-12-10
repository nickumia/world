#!/usr/bin/env python3
"""Load a starting list into the /checklist tool, once.

The list itself is private and never committed: it lives in a gitignored
JSON file (default private/checklist-seed.json) shaped like
    {"items": [{"name": ..., "recurrence": {...}, "area": ..., "notes": ...,
                "since": "YYYY-MM-DD"}]}
Each item is checked with the lambda's own validation before anything is
written.

    python3 scripts/seed-checklist.py --local   # .dev-data/ for npm run dev:local
    python3 scripts/seed-checklist.py --s3      # the private bucket (aws CLI, AWS_PROFILE)

Refuses to replace a list that already has items unless --force is given.
"""
import argparse
import json
import subprocess
import sys
import tempfile
import types
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUCKET = 'kamutiv-life-tracker-data'
KEY = 'checklist_data.json'


def load_lambda():
    # Only the validation helpers are used; boto3 isn't needed for that.
    if 'boto3' not in sys.modules:
        try:
            import boto3  # noqa: F401
        except ImportError:
            sys.modules['boto3'] = types.SimpleNamespace(client=lambda *a, **k: None, resource=lambda *a, **k: None,
                                                         __version__='local')
            sys.modules['botocore'] = types.ModuleType('botocore')
            sys.modules['botocore.exceptions'] = types.SimpleNamespace(ClientError=Exception)
    sys.path.insert(0, str(ROOT / 'infra' / 'lifegrowth'))
    import lambda_function
    return lambda_function


def build_doc(seed_path):
    lf = load_lambda()
    seed = json.loads(Path(seed_path).read_text())
    now = lf._now_iso()
    items = []
    for n, raw in enumerate(seed.get('items', []), 1):
        try:
            fields = lf.clean_item_fields(raw)
        except ValueError as e:
            sys.exit(f'item {n} ({raw.get("name")!r}): {e}')
        items.append({'id': uuid.uuid4().hex[:12], **fields, 'done': [],
                      'archived': False, 'created_at': now})
    return {'version': 1, 'items': items, 'metadata': {'seeded_at': now}}


def existing_items_s3():
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / KEY
        r = subprocess.run(['aws', 's3', 'cp', f's3://{BUCKET}/{KEY}', str(out)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            if '404' in r.stderr or 'Not Found' in r.stderr or 'does not exist' in r.stderr:
                return 0
            sys.exit(f'Could not check s3://{BUCKET}/{KEY}:\n{r.stderr}')
        return len(json.loads(out.read_text()).get('items', []))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument('--local', action='store_true', help='write .dev-data/checklist_data.json')
    where.add_argument('--s3', action='store_true', help=f'write s3://{BUCKET}/{KEY}')
    ap.add_argument('--seed', default=str(ROOT / 'private' / 'checklist-seed.json'))
    ap.add_argument('--force', action='store_true', help='replace a list that already has items')
    args = ap.parse_args()

    doc = build_doc(args.seed)
    body = json.dumps(doc, indent=2)

    if args.local:
        path = ROOT / '.dev-data' / KEY
        if path.exists() and json.loads(path.read_text()).get('items') and not args.force:
            sys.exit(f'{path} already has items; use --force to replace them.')
        path.parent.mkdir(exist_ok=True)
        path.write_text(body)
        print(f'Wrote {len(doc["items"])} items to {path}')
        return

    count = existing_items_s3()
    if count and not args.force:
        sys.exit(f's3://{BUCKET}/{KEY} already has {count} items; use --force to replace them.')
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as f:
        f.write(body)
    subprocess.run(['aws', 's3', 'cp', f.name, f's3://{BUCKET}/{KEY}',
                    '--content-type', 'application/json'], check=True)
    Path(f.name).unlink()
    print(f'Wrote {len(doc["items"])} items to s3://{BUCKET}/{KEY} at {datetime.now():%Y-%m-%d %H:%M}')


if __name__ == '__main__':
    main()
