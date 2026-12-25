"""The tools' 30-day sign-in (session tokens): python3 -m unittest infra/lifegrowth/test_session.py

Google is faked as in test_access.py; session tokens are real HS256 tokens.
Also checks that the shared "tool session" block is the same in the tools,
talks and billing lambdas.
"""
import json
import os
import re
import sys
import time
import unittest
from unittest import mock

import jwt
from botocore.exceptions import ClientError

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('AWS_DEFAULT_REGION', 'us-east-1')
os.environ.update({'GOOGLE_CLIENT_ID': 'client', 'OWNER_EMAILS': 'owner@example.com', 'USERS_TABLE': 'users', 'S3_BUCKET_NAME': 'bucket'})
import lambda_function as lf  # noqa: E402
from test_access import SignedInCase  # noqa: E402

SECRET = 's' * 48
HERE = os.path.dirname(os.path.abspath(__file__))
DAY = 86400


def shared_block(path):
    with open(path, encoding='utf-8') as f:
        text = f.read()
    m = re.search(r'^# -+ tool session \(shared block\)\n.*?^# -+ end tool session \(shared block\)\n', text, re.S | re.M)
    return m.group(0) if m else None


def session(secret=SECRET, **over):
    now = int(time.time())
    c = {'iss': lf.SESSION_ISSUER, 'aud': lf.SESSION_AUDIENCE, 'sub': 's-1', 'email': 'sam@example.com',
         'name': 'Sam', 'iat': now, 'exp': now + 30 * DAY, 'auth_time': now}
    c.update(over)
    return jwt.encode({k: v for k, v in c.items() if v is not None}, secret, algorithm='HS256')


def decode(token):
    return jwt.decode(token, SECRET, algorithms=['HS256'], audience=lf.SESSION_AUDIENCE)


class SharedBlockTest(unittest.TestCase):
    def test_the_three_lambdas_share_one_copy(self):
        mine = shared_block(os.path.join(HERE, 'lambda_function.py'))
        self.assertIsNotNone(mine)
        for other in ('../email-query/email_query.py', '../billing/billing.py'):
            self.assertEqual(shared_block(os.path.join(HERE, other)), mine,
                             f'{other}: keep the "tool session" block the same as lambda_function.py')


class SessionTest(SignedInCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(lf, 'session_secret', return_value=SECRET)
        p.start()
        self.addCleanup(p.stop)

    def issued(self, res):
        return res.get('headers', {}).get(lf.SESSION_HEADER)

    # -- issuing
    def test_a_google_sign_in_gets_a_30_day_session(self):
        now = int(time.time())
        with mock.patch.object(lf, 'verify_google_token', return_value={'email': 'sam@example.com', 'sub': 's-1', 'name': 'Sam', 'exp': now + 3600, 'iat': now}):
            c = decode(self.issued(self.call('fresh-google-token')))
        self.assertEqual(c['auth_time'], now)
        self.assertAlmostEqual(c['exp'], now + 30 * DAY, delta=5)
        self.assertEqual((c['email'], c['sub']), ('sam@example.com', 's-1'))

    def test_page_can_read_the_header(self):
        res = self.call('sam')
        self.assertEqual(res['headers']['Access-Control-Expose-Headers'], lf.SESSION_HEADER)

    def test_only_our_sites_can_read_answers(self):
        def allowed(origin, method='GET'):
            event = {'httpMethod': method, 'headers': {'origin': origin} if origin else None}
            return lf.lambda_handler(event, None)['headers']['Access-Control-Allow-Origin']
        with mock.patch.object(lf, 'CORS_ORIGINS', ['https://setsunaya.com', 'http://localhost:4321']):
            for method in ('GET', 'OPTIONS'):   # signed out: refusals carry the header too
                self.assertEqual(allowed('https://setsunaya.com', method), 'https://setsunaya.com')
                self.assertEqual(allowed('http://localhost:4321', method), 'http://localhost:4321')
                for other in ('https://evil.example', 'https://setsunaya.com.evil.example', 'null', None):
                    self.assertEqual(allowed(other, method), 'https://setsunaya.com')
        self.assertNotIn("'Access-Control-Allow-Origin': '*'", open(lf.__file__, encoding='utf-8').read())

    def test_refused_people_get_no_session(self):
        for token in ('stranger', 'pat', 'forged'):
            self.assertIsNone(self.issued(self.call(token)), token)

    def test_sessions_off_without_a_secret(self):
        with mock.patch.object(lf, 'session_secret', return_value=None):
            self.assertIsNone(self.issued(self.call('sam')))
            self.assertEqual(self.status(session()), 401)   # and none is accepted

    # -- using one
    def test_a_session_signs_in_without_google(self):
        lf.verify_google_token.side_effect = AssertionError('Google token checked')
        self.call(session(), '/nutrition')
        lf.s3.get_object.assert_called()   # past the access check

    def test_no_new_session_within_a_day(self):
        self.assertIsNone(self.issued(self.call(session(iat=int(time.time()) - 3600))))

    def test_renewed_once_a_day_keeping_the_google_sign_in_time(self):
        now = int(time.time())
        old = session(iat=now - 2 * DAY, exp=now + 28 * DAY, auth_time=now - 2 * DAY)
        c = decode(self.issued(self.call(old)))
        self.assertEqual(c['auth_time'], now - 2 * DAY)
        self.assertAlmostEqual(c['exp'], now + 30 * DAY, delta=5)

    def test_never_past_90_days_from_the_google_sign_in(self):
        now = int(time.time())
        c = decode(self.issued(self.call(session(iat=now - 2 * DAY, exp=now + 10 * DAY, auth_time=now - 70 * DAY))))
        self.assertEqual(c['exp'], now - 70 * DAY + 90 * DAY)
        # At the cap there's nothing to renew, and past it the session is refused.
        self.assertIsNone(self.issued(self.call(session(iat=now - 2 * DAY, exp=now + 20 * DAY, auth_time=now - 70 * DAY))))
        self.assertEqual(self.status(session(iat=now - 2 * DAY, exp=now + 2 * DAY, auth_time=now - 91 * DAY)), 401)

    def test_owner_session(self):
        user, denied = lf.authenticate({'headers': {'Authorization': 'Bearer ' + session(email='owner@example.com', sub='o-1')}})
        self.assertIsNone(denied)
        self.assertEqual(user['role'], 'owner')

    # -- revoking stays as fast as before
    def test_disabled_member_is_signed_out(self):
        res = self.call(session(email='pat@example.com', sub='p-1'))
        self.assertEqual(res['statusCode'], 403)
        self.assertTrue(json.loads(res['body'])['signed_out'])

    def test_removed_member_is_signed_out(self):
        del self.table.items['sam@example.com']
        res = self.call(session())
        self.assertEqual(res['statusCode'], 403)
        self.assertTrue(json.loads(res['body'])['signed_out'])

    def test_sign_out_everywhere_ends_renewed_sessions_too(self):
        now = int(time.time())
        self.table.items['sam@example.com'].update(sub='s-1', tokens_after=now - 60)
        # issued after the cutoff (a renewal), but the Google sign-in was before it
        res = self.call(session(iat=now, auth_time=now - DAY))
        self.assertEqual(res['statusCode'], 401)
        self.assertTrue(json.loads(res['body'])['signed_out'])

    def test_another_google_account_with_that_email_is_refused(self):
        self.table.items['sam@example.com']['sub'] = 's-1'
        self.assertEqual(self.status(session(sub='s-2')), 403)

    # -- forged or broken tokens
    def test_bad_sessions_are_401(self):
        now = int(time.time())
        for name, token in {
            'wrong secret': session(secret='x' * 48),
            'expired': session(iat=now - 40 * DAY, exp=now - 3600, auth_time=now - 40 * DAY),
            'other audience': session(aud='someone-else'),
            'other issuer': session(iss='https://accounts.google.com'),
            'no auth_time': session(auth_time=None),
            'no email': session(email=None),
            'tampered': session()[:-3] + 'abc',
            'alg none': jwt.encode({'sub': 's-1', 'email': 'sam@example.com'}, None, algorithm='none'),
        }.items():
            self.assertEqual(self.status(token), 401, name)


class SecretTest(unittest.TestCase):
    def setUp(self):
        lf._session_secret.update(value=None, next=0.0)
        self.addCleanup(lf._session_secret.update, value=None, next=0.0)
        self.ssm = mock.Mock()
        for p in (mock.patch.object(lf, 'SESSION_SECRET_PARAM', '/setsuna/tools/session-secret'),
                  mock.patch('boto3.client', return_value=self.ssm)):
            p.start()
            self.addCleanup(p.stop)

    def answer(self, value):
        self.ssm.get_parameter.side_effect = None
        self.ssm.get_parameter.return_value = {'Parameter': {'Value': value}}

    def fail(self, code):
        self.ssm.get_parameter.side_effect = ClientError({'Error': {'Code': code}}, 'GetParameter')

    def test_read_once_then_every_10_minutes(self):
        self.answer(SECRET)
        self.assertEqual(lf.session_secret(now=0), SECRET)
        self.answer('n' * 40)
        self.assertEqual(lf.session_secret(now=599), SECRET)
        self.assertEqual(lf.session_secret(now=600), 'n' * 40)   # a rotation takes effect
        self.assertEqual(self.ssm.get_parameter.call_count, 2)

    def test_a_blip_keeps_the_last_good_secret(self):
        self.answer(SECRET)
        lf.session_secret(now=0)
        self.fail('ThrottlingException')
        self.assertEqual(lf.session_secret(now=600), SECRET)
        self.answer('n' * 40)
        self.assertEqual(lf.session_secret(now=660), 'n' * 40)   # tried again after a minute

    def test_missing_or_short_turns_sessions_off(self):
        self.fail('ParameterNotFound')
        self.assertIsNone(lf.session_secret(now=0))
        self.answer('short')
        self.assertIsNone(lf.session_secret(now=600))

    def test_unset_parameter_reads_nothing(self):
        with mock.patch.object(lf, 'SESSION_SECRET_PARAM', ''):
            self.assertIsNone(lf.session_secret(now=0))
        self.ssm.get_parameter.assert_not_called()


if __name__ == '__main__':
    unittest.main()
