"""Calls per person: python3 -m unittest infra/lifegrowth/test_calls.py

The invite table is faked.
"""
import calendar
import os
import re
import unittest
from unittest import mock

from botocore.exceptions import ClientError
from test_access import SignedInCase, lf

HERE = os.path.dirname(os.path.abspath(__file__))
SAM = {'email': 'sam@example.com', 'role': 'member'}
OWNER = {'email': 'owner@example.com', 'role': 'owner'}
NOON = calendar.timegm((2026, 12, 31, 12, 0, 0))
OK = {'statusCode': 200, 'body': '{}'}


class FakeTable:
    """The updates record_call makes, on {key: {field: number}}."""

    def __init__(self, *emails):
        self.items = {e: {} for e in emails}

    def update_item(self, TableName, Key, UpdateExpression, ExpressionAttributeValues, ExpressionAttributeNames=None, ConditionExpression=None):
        key, now = Key['email']['S'], int(ExpressionAttributeValues[':now']['N'])
        if ConditionExpression == 'attribute_exists(email)' and key not in self.items:
            raise ClientError({'Error': {'Code': 'ConditionalCheckFailedException'}}, 'UpdateItem')
        item = self.items.setdefault(key, {})
        if 'ADD' not in UpdateExpression:
            item['last_used_at'] = now
            return
        item['last_call_at'] = now
        item.setdefault('counted_from', now)
        for k in ('calls', ExpressionAttributeNames['#month']):
            item[k] = item.get(k, 0) + 1


class CallsTest(SignedInCase):
    def setUp(self):
        super().setUp()
        self.db = FakeTable('sam@example.com')
        p = mock.patch.object(lf, 'calls_db', return_value=self.db)
        p.start()
        self.addCleanup(p.stop)

    def test_tools_get_the_counts_and_people_only_their_last_use(self):
        for tool, at in (('nutrition', NOON), ('energy', NOON + 1), ('nutrition', NOON + 86400)):   # the last is in January
            lf.record_call(tool, SAM, at)
        self.assertEqual(self.db.items, {
            'sam@example.com': {'last_used_at': NOON + 86400},
            'tool:nutrition': {'last_call_at': NOON + 86400, 'counted_from': NOON, 'calls': 2, 'calls_2026_12': 1, 'calls_2027_01': 1},
            'tool:energy': {'last_call_at': NOON + 1, 'counted_from': NOON + 1, 'calls': 1, 'calls_2026_12': 1}})

    def test_a_burst_saves_the_last_use_once_but_counts_every_call(self):
        for second in (0, 1, 2, lf.LAST_USE_SAVE_S - 1):
            lf.record_call('nutrition', SAM, NOON + second)
        self.assertEqual(self.db.items['sam@example.com'], {'last_used_at': NOON})
        self.assertEqual(self.db.items['tool:nutrition']['calls'], 4)
        lf.record_call('nutrition', SAM, NOON + lf.LAST_USE_SAVE_S)
        self.assertEqual(self.db.items['sam@example.com'], {'last_used_at': NOON + lf.LAST_USE_SAVE_S})

    def test_owners_are_saved_without_an_invite(self):
        lf.record_call('energy', OWNER, NOON)
        self.assertEqual(self.db.items['owner@example.com'], {'last_used_at': NOON})

    def test_someone_just_removed_isnt_brought_back(self):
        lf.record_call('energy', {'email': 'gone@example.com', 'role': 'member'}, NOON)
        self.assertNotIn('gone@example.com', self.db.items)

    def test_an_item_with_only_a_last_use_gives_no_access(self):
        self.table.items['who@example.com'] = {'email': 'who@example.com', 'last_used_at': NOON}
        self.assertEqual(self.status('stranger'), 403)

    def test_using_a_tool_counts_and_being_refused_does_not(self):
        with mock.patch.object(lf, 'handle_nutrition', return_value=OK):
            self.assertEqual(self.status('sam', '/checklist'), 403)
            self.assertEqual(self.db.items, {'sam@example.com': {}})
            self.assertEqual((self.status('sam'), self.status('sam')), (200, 200))
        self.assertEqual(self.db.items['tool:nutrition']['calls'], 2)

    def test_a_failed_count_never_fails_the_request(self):
        self.db.update_item = mock.Mock(side_effect=RuntimeError('down'))
        with mock.patch.object(lf, 'handle_nutrition', return_value=OK):
            self.assertEqual(self.status('sam'), 200)

    def test_both_lambdas_share_one_copy(self):
        def block(path):
            with open(os.path.join(HERE, path), encoding='utf-8') as f:
                m = re.search(r'^# -+ calls \(shared block\)\n.*?^# -+ end calls \(shared block\)\n', f.read(), re.S | re.M)
            return m and m.group(0)
        self.assertIsNotNone(block('lambda_function.py'))
        self.assertEqual(block('../email-query/email_query.py'), block('lambda_function.py'))


if __name__ == '__main__':
    unittest.main()
