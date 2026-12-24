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


class FakeBucket:
    """Versioned bucket: key -> list of (version_id, body or None for a delete marker)."""
    def __init__(self, objects):
        self.objects = {k: [('v0', json.dumps(v))] for k, v in objects.items()}

    def live(self):
        return {k: json.loads(h[-1][1]) for k, h in self.objects.items() if h[-1][1] is not None}

    def get_paginator(self, name):
        def paginate(Prefix, **_):
            if name == 'list_object_versions':
                yield {'Versions': [{'Key': k, 'VersionId': h[-1][0], 'IsLatest': True}
                                    for k, h in self.objects.items() if k.startswith(Prefix) and h[-1][1] is not None]}
            else:
                yield {'Contents': [{'Key': k} for k in self.live() if k.startswith(Prefix)]}
        return SimpleNamespace(paginate=paginate)

    def get_object(self, Bucket, Key):
        return {'Body': io.BytesIO(self.objects[Key][-1][1].encode()), 'ETag': self.objects[Key][-1][0]}

    def put_object(self, Bucket, Key, Body, IfMatch, **_):
        assert IfMatch == self.objects[Key][-1][0]
        self.objects[Key].append((f"v{len(self.objects[Key])}", Body))

    def delete_object(self, Bucket, Key):
        self.objects[Key].append(('marker', None))


class FakeTable:
    def __init__(self, items):
        self.items = {i['email']: dict(i) for i in items}

    def get_item(self, Key, **_):
        return {'Item': dict(self.items[Key['email']])} if Key['email'] in self.items else {}

    def update_item(self, Key, ExpressionAttributeNames, ExpressionAttributeValues, **_):
        if Key['email'] not in self.items:
            raise mu.ClientError({'Error': {'Code': 'ConditionalCheckFailedException'}}, 'UpdateItem')
        for i, name in enumerate(ExpressionAttributeNames.values()):
            self.items[Key['email']][name] = ExpressionAttributeValues[f':v{i}']

    def delete_item(self, Key):
        self.items.pop(Key['email'], None)


class PurgeTest(unittest.TestCase):
    def setUp(self):
        sam_inbox, pat_inbox = mu.inbox_key('sam@example.com'), mu.inbox_key('pat@example.com')
        self.bucket = FakeBucket({
            'users/222/nutrition.json': {'days': {}},
            'users/222/checklist.json': {'items': []},
            'users/333/nutrition.json': {'days': {}},                      # Pat's, untouched
            sam_inbox: {'from': {'333': {'items': []}}},                   # what Pat shares with Sam
            pat_inbox: {'from': {'222': {'items': [1]}, '444': {'items': [2]}}},   # Sam's (and someone else's) items for Pat
        })
        self.sam_inbox, self.pat_inbox = sam_inbox, pat_inbox
        self.table = FakeTable([{'email': 'sam@example.com', 'sub': '222'}, {'email': 'pat@example.com', 'sub': '333'}])
        self.waited = []

    def purge(self, email='sam@example.com', **kw):
        out = io.StringIO()
        with redirect_stdout(out):
            mu.purge(email, self.table, self.bucket, wait=self.waited.append, **kw)
        return out.getvalue()

    def test_removes_invite_files_inbox_and_shared_copies(self):
        out = self.purge(yes=True)
        live = self.bucket.live()
        self.assertNotIn('sam@example.com', self.table.items)
        self.assertEqual(sorted(live), sorted(['users/333/nutrition.json', self.pat_inbox]))
        self.assertEqual(live[self.pat_inbox]['from'], {'444': {'items': [2]}})   # only Sam's entry went
        self.assertIn('pat@example.com', self.table.items)
        self.assertEqual(self.waited, [mu.LAMBDA_MEMBER_CACHE_S + 5])            # waited out warm lambdas
        self.assertIn('restore 222 v0 --file checklist', out)
        self.assertIn('restore 222 v0 --file nutrition', out)

    def test_history_is_kept_for_restore(self):
        self.purge(yes=True)
        self.assertEqual(self.bucket.objects['users/222/nutrition.json'][0], ('v0', json.dumps({'days': {}})))

    def test_wrong_confirmation_changes_nothing(self):
        with mock.patch('builtins.input', return_value='pat@example.com'), self.assertRaises(SystemExit):
            self.purge()
        self.assertIn('sam@example.com', self.table.items)
        self.assertEqual(len(self.bucket.live()), 5)
        self.assertFalse(self.table.items['sam@example.com'].get('disabled'))

    def test_already_disabled_needs_no_wait(self):
        self.table.items['sam@example.com']['disabled'] = True
        self.purge(yes=True)
        self.assertEqual(self.waited, [])

    def test_never_signed_in_removes_invite_and_inbox(self):
        del self.table.items['sam@example.com']['sub']
        self.purge(yes=True)
        self.assertNotIn(self.sam_inbox, self.bucket.live())
        self.assertIn('users/222/nutrition.json', self.bucket.live())   # no account ID: not theirs to touch

    def test_not_invited_is_refused(self):
        with self.assertRaises(SystemExit):
            self.purge('owner@example.com', yes=True)

    def test_deletes_the_talks_they_host(self):
        db = mock.Mock()
        db.scan.return_value = {'Items': [{'slug': {'S': 'sams-talk'}}]}
        db.query.return_value = {'Items': [{'talk': {'S': 'sams-talk'}, 'email': {'S': 'a@x.com'}}]}
        db.batch_write_item.return_value = {}
        self.purge(yes=True, talks=db)
        self.assertEqual(db.scan.call_args.kwargs['ExpressionAttributeValues'], {':h': {'S': '222'}})
        deleted = db.batch_write_item.call_args.kwargs['RequestItems'][mu.SIGNUPS_TABLE]
        self.assertEqual(deleted, [{'DeleteRequest': {'Key': {'talk': {'S': 'sams-talk'}, 'email': {'S': 'a@x.com'}}}}])
        self.assertEqual([c.kwargs for c in db.delete_item.call_args_list],
                         [{'TableName': n, 'Key': {'slug': {'S': 'sams-talk'}}} for n in (mu.LOGOS_TABLE, mu.TALKS_TABLE)])

    def test_signout_sets_the_cutoff(self):
        self.assertTrue(mu.set_member(self.table, 'sam@example.com', tokens_after=123))
        self.assertEqual(self.table.items['sam@example.com']['tokens_after'], 123)
        self.assertFalse(mu.set_member(self.table, 'nobody@example.com', tokens_after=1))


if __name__ == '__main__':
    unittest.main()


class AddMemberTest(unittest.TestCase):
    """Free access by hand never drops tools someone pays for (infra/billing)."""

    class Table:
        def __init__(self, item=None):
            self.item, self.update = item, None

        def get_item(self, Key):
            return {'Item': self.item} if self.item else {}

        def update_item(self, **kw):
            self.update = kw

    def add(self, table, tools):
        with redirect_stdout(io.StringIO()) as out:
            got = mu.add_member(table, 'sam@example.com', 'Sam', tools)
        return got, out.getvalue()

    def test_new_free_invite(self):
        table = self.Table()
        got, _ = self.add(table, ['nutrition'])
        self.assertEqual(got, ['nutrition'])
        self.assertEqual(table.update['ExpressionAttributeValues'][':t'], ['nutrition'])

    def test_paid_tools_are_kept(self):
        table = self.Table({'email': 'sam@example.com', 'tools': ['checklist'], 'billed': {'checklist'}})
        got, out = self.add(table, ['nutrition'])
        self.assertEqual(got, ['nutrition', 'checklist'])
        self.assertIn('keeping paid tool(s): checklist', out)


class WelcomeEmailTest(unittest.TestCase):
    """`add` emails people about tools that are new to them, and only those."""

    def add(self, *args, item=None, fail=None):
        table, ses = AddMemberTest.Table(item), mock.Mock()
        table.get_item = lambda **_: {'Item': item} if item else {}
        ses.send_email.side_effect = fail
        with mock.patch.object(mu.boto3, 'resource', return_value=mock.Mock(**{'Table.return_value': table})), \
                mock.patch.object(mu.boto3, 'client', return_value=ses), \
                mock.patch.object(sys, 'argv', ['manage_users.py', 'add', 'Sam@Example.com', *args]), \
                redirect_stdout(io.StringIO()) as out:
            mu.main()
        self.assertIsNotNone(table.update)   # access is given every time
        return [c.kwargs for c in ses.send_email.call_args_list], out.getvalue()

    def test_a_new_person_gets_a_friendly_welcome(self):
        (sent,), _ = self.add('--tools', 'talks')
        body = sent['Content']['Simple']
        self.assertEqual((sent['Destination']['ToAddresses'], sent['ReplyToAddresses']), (['sam@example.com'], ['hello@setsunaya.com']))
        self.assertEqual(body['Subject']['Data'], 'Looseleaf is open')
        text = body['Body']['Text']['Data']
        self.assertTrue(text.startswith("Hi!\n\nI'm so happy you're here! Looseleaf is open for you now:\nhttps://setsunaya.com/talks\n"))
        self.assertIn("It's on me, so there's nothing to pay.", text)
        self.assertNotIn('/manage', text)

    def test_only_new_tools_are_announced(self):
        has = {'email': 'sam@example.com', 'tools': ['checklist']}
        (sent,), _ = self.add('--tools', 'checklist,talks', item=has)
        self.assertEqual(sent['Content']['Simple']['Subject']['Data'], 'Looseleaf is open')
        self.assertNotIn('so happy', sent['Content']['Simple']['Body']['Text']['Data'])
        self.assertEqual(self.add('--tools', 'checklist', item=has)[0], [])
        self.assertEqual(self.add('--tools', 'talks', item=dict(has, disabled=True))[0], [])

    def test_no_email_and_a_failed_send(self):
        self.assertEqual(self.add('--tools', 'talks', '--no-email')[0], [])
        _, out = self.add('--tools', 'checklist,talks', fail=mu.ClientError({'Error': {'Code': 'AccessDenied'}}, 'SendEmail'))
        self.assertIn("wasn't sent", out)
        self.assertIn('Checklist and Looseleaf are open', out)   # the text to send by hand
