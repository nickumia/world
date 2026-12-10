"""Admin recovery commands in manage_users.py, against a fake versioned bucket."""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import manage_users as mu  # noqa: E402

KEY = 'users/222/nutrition.json'


class FakeVersionedS3:
    def __init__(self):
        self.versions = []   # (version_id, body, time), oldest first

    def add(self, doc):
        self.versions.append((f"v{len(self.versions) + 1}", json.dumps(doc), datetime(2026, 12, 1) + timedelta(hours=len(self.versions))))

    def get_paginator(self, name):
        def paginate(**_):
            if name == 'list_object_versions':
                yield {'Versions': [{'Key': KEY, 'VersionId': v, 'LastModified': t, 'IsLatest': i == len(self.versions) - 1}
                                    for i, (v, _, t) in enumerate(self.versions)]}
            else:
                yield {'Contents': [{'Key': KEY, 'LastModified': self.versions[-1][2], 'Size': 10}]}
        return SimpleNamespace(paginate=paginate)

    def get_object(self, Bucket, Key, VersionId):
        return {'Body': io.BytesIO(next(b for v, b, _ in self.versions if v == VersionId).encode())}

    def head_object(self, Bucket, Key, VersionId):
        if not any(v == VersionId for v, _, _ in self.versions):
            raise RuntimeError('NoSuchVersion')

    def copy_object(self, Bucket, Key, CopySource, **_):
        body = next(b for v, b, _ in self.versions if v == CopySource['VersionId'])
        self.add(json.loads(body))

    def current(self):
        return json.loads(self.versions[-1][1])


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.s3 = FakeVersionedS3()
        self.s3.add({'days': {'2026-12-01': {}}, 'metadata': {}})
        self.s3.add({'days': {'2026-12-01': {}, '2026-12-02': {}}, 'metadata': {}})
        self.s3.add({'days': {}, 'metadata': {'reset_at': 'x'}})          # "Delete all my data"
        self.table = mock.Mock(**{'get_item.return_value': {'Item': {'email': 'sam@example.com', 'sub': '222'}},
                                  'scan.return_value': {'Items': [{'email': 'sam@example.com', 'sub': '222'}]}})
        p = mock.patch.object(mu.boto3, 'client', return_value=self.s3)
        p.start()
        self.addCleanup(p.stop)

    def run_cmd(self, **kw):
        out = io.StringIO()
        with redirect_stdout(out):
            mu.data_command(SimpleNamespace(limit=20, **kw), self.table)
        return out.getvalue()

    def test_versions_lists_newest_first_and_flags_reset(self):
        out = self.run_cmd(cmd='versions', who='sam@example.com').splitlines()
        self.assertIn('3 versions', out[0])
        self.assertTrue(out[1].startswith('v3') and 'RESET' in out[1] and 'current' in out[1])
        self.assertIn('2 days 2026-12-01..2026-12-02', out[2])

    def test_restore_brings_back_an_earlier_version_and_keeps_history(self):
        self.run_cmd(cmd='restore', who='222', version_id='v2')
        self.assertEqual(sorted(self.s3.current()['days']), ['2026-12-01', '2026-12-02'])
        self.assertEqual(len(self.s3.versions), 4)          # the reset version is still there
        self.run_cmd(cmd='restore', who='222', version_id='v3')   # and the restore can be undone
        self.assertEqual(self.s3.current()['days'], {})

    def test_restore_unknown_version_changes_nothing(self):
        with self.assertRaises(RuntimeError):
            self.run_cmd(cmd='restore', who='222', version_id='nope')
        self.assertEqual(len(self.s3.versions), 3)

    def test_files_maps_folders_to_emails(self):
        self.assertIn('sam@example.com', self.run_cmd(cmd='files'))


if __name__ == '__main__':
    unittest.main()
