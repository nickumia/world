"""Access rules for the tools lambda: python3 -m unittest infra/lifegrowth/test_access.py

No AWS or Google calls: token verification, the users table and S3 are faked.
"""
import json
import os
import sys
import unittest
from unittest import mock

from botocore.exceptions import ClientError

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('AWS_DEFAULT_REGION', 'us-east-1')
os.environ.update({'GOOGLE_CLIENT_ID': 'client', 'OWNER_EMAILS': 'owner@example.com', 'USERS_TABLE': 'users', 'S3_BUCKET_NAME': 'bucket'})
import lambda_function as lf  # noqa: E402

TOKENS = {  # token -> identity Google would return
    'owner': {'email': 'owner@example.com', 'sub': 'o-1', 'name': 'Owner'},
    'sam': {'email': 'sam@example.com', 'sub': 's-1', 'name': 'Sam'},
    'sam-other-account': {'email': 'sam@example.com', 'sub': 's-2', 'name': 'Sam?'},
    'pat': {'email': 'pat@example.com', 'sub': 'p-1', 'name': 'Pat'},
    'stranger': {'email': 'who@example.com', 'sub': 'x-1', 'name': 'Who'},
}


class FakeTable:
    def __init__(self, items):
        self.items = {i['email']: dict(i) for i in items}
        self.fail = False

    def get_item(self, Key, **_):
        if self.fail:
            raise ClientError({'Error': {'Code': 'InternalServerError'}}, 'GetItem')
        item = self.items.get(Key['email'])
        return {'Item': dict(item)} if item else {}

    def update_item(self, Key, ExpressionAttributeValues, **_):
        item = self.items.get(Key['email'])
        sub = ExpressionAttributeValues[':s']
        if not item or (item.get('sub') and item['sub'] != sub):
            raise ClientError({'Error': {'Code': 'ConditionalCheckFailedException'}}, 'UpdateItem')
        item['sub'] = sub


class SignedInCase(unittest.TestCase):
    """Fakes Google, the users table and S3 (any S3 access raises)."""

    def setUp(self):
        lf._verified_tokens.clear()
        lf._members.clear()
        lf._buckets.clear()
        lf._last_use_saved.clear()
        self.table = FakeTable([
            {'email': 'sam@example.com', 'name': 'Sam', 'role': 'member', 'tools': ['nutrition']},
            {'email': 'pat@example.com', 'name': 'Pat', 'role': 'member', 'tools': ['nutrition'], 'disabled': True},
        ])
        patches = [
            mock.patch.object(lf, 'verify_google_token', side_effect=lambda t: dict(TOKENS[t], exp=4102444800, iat=1000) if t in TOKENS else None),
            mock.patch.object(lf, 'users_table', return_value=self.table),
            mock.patch.object(lf, 'calls_db', return_value=mock.Mock()),   # test_calls.py covers it
            # Any S3 access means a request got past the access check.
            mock.patch.object(lf, 's3', mock.Mock(**{'get_object.side_effect': AssertionError('S3 read'), 'put_object.side_effect': AssertionError('S3 write')})),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def call(self, token, path='/nutrition', method='GET'):
        event = {'httpMethod': method, 'resource': path, 'headers': {'Authorization': f'Bearer {token}'} if token else {}}
        return lf.lambda_handler(event, None)

    def status(self, *a, **k):
        return self.call(*a, **k)['statusCode']


class AccessTest(SignedInCase):
    # -- who gets in
    def test_no_token_is_401(self):
        self.assertEqual(self.status(None), 401)

    def test_bad_token_is_401(self):
        self.assertEqual(self.status('forged'), 401)

    def test_stranger_is_403(self):
        self.assertEqual(self.status('stranger'), 403)

    def test_disabled_member_is_403(self):
        self.assertEqual(self.status('pat'), 403)

    def test_unconfigured_fails_closed(self):
        with mock.patch.object(lf, 'OWNER_EMAILS', set()):
            self.assertEqual(self.status('owner'), 500)

    def test_table_error_fails_closed(self):
        self.table.fail = True
        self.assertEqual(self.status('sam'), 503)

    # -- what owners and members can reach
    def test_owner_reaches_every_tool(self):
        user, denied = lf.authenticate({'headers': {'Authorization': 'Bearer owner'}})
        self.assertIsNone(denied)
        self.assertEqual(user['role'], 'owner')
        for tool in lf.TOOLS:
            self.assertTrue(lf.can_use(user, tool), tool)

    def test_member_cannot_reach_single_user_tools(self):
        for path in ('/checklist', '/fitness', '/energy', '/tracker'):
            self.assertEqual(self.status('sam', path), 403, path)
            self.assertEqual(self.status('sam', path, 'POST'), 403, path)

    def test_member_reaches_nutrition(self):
        # past the access check = it went on to read S3 (which the fake refuses)
        self.call('sam', '/nutrition')
        lf.s3.get_object.assert_called()

    def test_listed_tool_not_yet_multi_user_is_blocked(self):
        with mock.patch.object(lf, 'MULTI_USER_TOOLS', frozenset()):
            self.assertEqual(self.status('sam', '/nutrition'), 403)
            lf.s3.get_object.assert_not_called()

    def test_member_reaches_only_listed_multi_user_tools(self):
        with mock.patch.object(lf, 'MULTI_USER_TOOLS', frozenset({'nutrition', 'checklist'})):
            user, _ = lf.authenticate({'headers': {'Authorization': 'Bearer sam'}})
            self.assertTrue(lf.can_use(user, 'nutrition'))
            self.assertFalse(lf.can_use(user, 'checklist'))   # safe, but not in Sam's tools
            self.assertFalse(lf.can_use(user, 'energy'))

    def test_after_access_ends_they_can_delete_everything_and_save_nothing(self):
        def post(token, path, body):
            return lf.lambda_handler({'httpMethod': 'POST', 'resource': path, 'body': json.dumps(body),
                                      'headers': {'Authorization': f'Bearer {token}'}}, None)
        self.assertTrue(self.body('sam', '/checklist')['can_delete'])
        with mock.patch.object(lf, 'delete_checklist', return_value=lf._checklist_doc({})) as gone, \
                mock.patch.object(lf, 'checklist_response', return_value={'items': []}):
            for body in ({'action': 'save_item', 'confirm': 'delete'}, [], {'action': 'delete_all_data'}):
                self.assertIn(post('sam', '/checklist', body)['statusCode'], (400, 403))
            self.assertEqual(post('sam', '/energy', {'action': 'delete_all_data', 'confirm': 'delete'})['statusCode'], 403)
            self.assertEqual(post('stranger', '/checklist', {'action': 'delete_all_data', 'confirm': 'delete'})['statusCode'], 403)
            gone.assert_not_called()
            res = post('sam', '/checklist', {'action': 'delete_all_data', 'confirm': 'delete'})
            self.assertEqual((res['statusCode'], json.loads(res['body'])), (200, {'ok': True}))
            self.assertEqual(gone.call_args.args[0]['sub'], 's-1')

    def test_after_access_ends_only_the_download_is_open(self):
        def export(token, path):
            event = {'httpMethod': 'GET', 'resource': path, 'queryStringParameters': {'export': '1'},
                     'headers': {'Authorization': f'Bearer {token}'}}
            return lf.lambda_handler(event, None)
        saved = {'items': [], 'spaces': []}
        lf.s3.get_object.side_effect = None
        lf.s3.get_object.return_value = {'Body': mock.Mock(read=lambda: json.dumps(saved).encode()), 'ETag': '"e"'}
        res = export('sam', '/checklist')   # Sam's checklist access ended; the file is still there
        self.assertEqual(res['statusCode'], 200)
        self.assertIn('items', json.loads(res['body']))
        # Everything else stays refused, and says a download is possible.
        body = self.body('sam', '/checklist')
        self.assertEqual((body.get('no_access'), body.get('can_export')), (True, True))
        self.assertEqual(self.status('sam', '/checklist', 'POST'), 403)
        self.assertEqual(export('sam', '/energy')['statusCode'], 403)          # not a downloadable tool
        self.assertEqual(export('stranger', '/checklist')['statusCode'], 403)  # never invited
        # Nothing saved: a plain 404.
        lf.s3.get_object.side_effect = ClientError({'Error': {'Code': 'NoSuchKey'}}, 'GetObject')
        self.assertEqual(export('sam', '/checklist')['statusCode'], 404)

    def test_tool_from_path(self):
        self.assertEqual(lf.tool_for_path('/nutrition'), 'nutrition')
        self.assertEqual(lf.tool_for_path('/tools/checklist/'), 'checklist')
        self.assertEqual(lf.tool_for_path('/tracker'), 'tracker')
        self.assertEqual(lf.tool_for_path('/nutrition-x'), 'tracker')   # not a lookalike match

    # -- account binding
    def test_first_sign_in_binds_account(self):
        user, denied = lf.authenticate({'headers': {'Authorization': 'Bearer sam'}})
        self.assertIsNone(denied)
        self.assertEqual(user['sub'], 's-1')
        self.assertEqual(self.table.items['sam@example.com']['sub'], 's-1')

    def test_other_account_with_same_email_is_refused(self):
        lf.authenticate({'headers': {'Authorization': 'Bearer sam'}})
        lf._members.clear()
        _, denied = lf.authenticate({'headers': {'Authorization': 'Bearer sam-other-account'}})
        self.assertEqual(denied[0], 403)

    # -- ending sessions (#189)
    def body(self, *a, **k):
        return json.loads(self.call(*a, **k)['body'])

    def test_refused_account_tells_the_page_to_sign_out(self):
        self.assertTrue(self.body('pat').get('signed_out'))        # disabled
        self.assertTrue(self.body('stranger').get('signed_out'))   # not invited / removed

    def test_tool_refusal_and_expiry_keep_the_session(self):
        self.assertNotIn('signed_out', self.body('sam', '/energy'))   # just not this tool
        self.assertNotIn('signed_out', self.body('forged'))           # expired/invalid token

    def test_signout_refuses_older_tokens(self):
        self.table.items['sam@example.com']['tokens_after'] = 2000   # TOKENS issued at iat=1000
        res = self.call('sam')
        self.assertEqual(res['statusCode'], 401)
        self.assertTrue(json.loads(res['body'])['signed_out'])

    def test_signout_lets_newer_tokens_in(self):
        self.table.items['sam@example.com']['tokens_after'] = 500
        user, denied = lf.authenticate({'headers': {'Authorization': 'Bearer sam'}})
        self.assertIsNone(denied)

    def test_member_tool_list_ignores_unknown_tools(self):
        self.table.items['sam@example.com']['tools'] = ['nutrition', 'admin']
        user, _ = lf.authenticate({'headers': {'Authorization': 'Bearer sam'}})
        self.assertEqual(user['tools'], ['nutrition'])



class PersonLimitTest(SignedInCase):
    """Each person has their own request budget (#196)."""

    def test_budget_refills_over_time(self):
        burst = int(lf.PERSON_BURST)
        for _ in range(burst):
            self.assertEqual(lf.take_request('a@example.com', now=100), 0)
        wait = lf.take_request('a@example.com', now=100)
        self.assertAlmostEqual(wait, 1 / lf.PERSON_RATE)
        self.assertEqual(lf.take_request('a@example.com', now=100 + 1 / lf.PERSON_RATE), 0)

    def test_budget_never_exceeds_burst(self):
        lf.take_request('a@example.com', now=0)
        for _ in range(int(lf.PERSON_BURST)):
            self.assertEqual(lf.take_request('a@example.com', now=1e6), 0)
        self.assertGreater(lf.take_request('a@example.com', now=1e6), 0)

    def test_over_budget_is_429_and_others_still_get_in(self):
        for _ in range(int(lf.PERSON_BURST)):
            self.call('sam')
        res = self.call('sam')
        self.assertEqual(res['statusCode'], 429)
        body = json.loads(res['body'])
        self.assertGreaterEqual(body['retry_after'], 1)
        self.assertEqual(res['headers']['Retry-After'], str(body['retry_after']))
        # The refused request never reached the tool.
        lf.s3.get_object.reset_mock()
        self.call('sam')
        lf.s3.get_object.assert_not_called()
        # Someone else's budget is untouched.
        self.call('owner', '/energy')
        lf.s3.get_object.assert_called()

    def test_refused_sign_in_does_not_spend_budget(self):
        for _ in range(int(lf.PERSON_BURST) + 5):
            self.assertEqual(self.status('stranger'), 403)
        self.assertNotIn('who@example.com', lf._buckets)


if __name__ == '__main__':
    unittest.main()
