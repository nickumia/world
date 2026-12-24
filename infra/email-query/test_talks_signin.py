"""Google sign-in on /talks (#189): python3 -m unittest test_talks_signin.py

Real RS256 tokens from a throwaway key; Google's key set is faked.
"""
import base64
import json
import os
import sys
import time
import unittest
from unittest import mock

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('AWS_DEFAULT_REGION', 'us-east-1')
os.environ.update({'GOOGLE_CLIENT_ID': 'client', 'ALLOWED_EMAILS': 'owner@example.com'})
import email_query as eq  # noqa: E402

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(key=KEY, **over):
    now = int(time.time())
    c = dict({'iss': 'accounts.google.com', 'aud': 'client', 'sub': '1', 'email': 'Owner@Example.com',
              'email_verified': True, 'iat': now, 'exp': now + 3600}, **over)
    return jwt.encode(c, key, algorithm='RS256', headers={'kid': 'k1'})


def auth(tok):
    """None if let in, else the refusal (status, message, end_session)."""
    return eq.authenticate({'headers': {'authorization': 'Bearer ' + tok}})[1]


class TalksSignInTest(unittest.TestCase):
    def setUp(self):
        eq._verified_tokens.clear()
        client = jwt.PyJWKClient(eq.GOOGLE_CERTS_URL)
        jwk = dict(json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())), kid='k1', alg='RS256')
        self.fetch = mock.patch.object(client, 'fetch_data', return_value={'keys': [jwk]}).start()
        mock.patch.object(eq, '_google_keys', client).start()
        self.addCleanup(mock.patch.stopall)

    def test_owner_gets_in(self):
        self.assertIsNone(auth(token()))

    def test_refusals(self):
        with mock.patch.object(eq, 'USERS_TABLE', ''):   # no table: only owners
            self.assertEqual(auth(token(email='who@example.com'))[0], 403)
        for bad in (token(aud='other'), token(key=OTHER), token(email_verified=False),
                    token(iat=0, exp=int(time.time()) - 600), 'garbage'):
            eq._verified_tokens.clear()
            self.assertEqual(auth(bad)[0], 401)

    def test_keys_unreachable_or_pyjwt_missing_is_503(self):
        self.fetch.side_effect = jwt.PyJWKClientConnectionError('down')
        self.assertEqual(auth(token())[0], 503)
        with mock.patch.object(eq, 'jwt', None), mock.patch.object(eq, '_google_keys', None):
            self.assertEqual(auth(token())[0], 503)



# ---------------------------------------------------------------- hosts (#229)

class FakeDb:
    """Just enough of the DynamoDB client for the users table and talks."""
    class exceptions:
        class ConditionalCheckFailedException(Exception):
            pass

    def __init__(self):
        self.users, self.talks, self.signups, self.logos = {}, {}, {}, {}

    def get_item(self, TableName, Key, **_):
        if TableName == 'users':
            u = self.users.get(Key['email']['S'])
            if not u:
                return {}
            item = {'email': {'S': Key['email']['S']}, 'tools': {'L': [{'S': t} for t in u.get('tools', [])]}}
            if u.get('sub'):
                item['sub'] = {'S': u['sub']}
            if u.get('disabled'):
                item['disabled'] = {'BOOL': True}
            if u.get('tokens_after'):
                item['tokens_after'] = {'N': str(u['tokens_after'])}
            return {'Item': item}
        t = (self.logos if TableName == 'logos' else self.talks).get(Key['slug']['S'])
        return {'Item': t} if t else {}

    def update_item(self, TableName, Key, ExpressionAttributeValues, **_):
        if TableName == 'users' and ':now' in ExpressionAttributeValues:   # a call
            self.calls = getattr(self, 'calls', []) + [Key['email']['S']]
            return {}
        if TableName == 'users':
            u = self.users.get(Key['email']['S'])
            sub = ExpressionAttributeValues[':s']['S']
            if u is None or (u.get('sub') and u['sub'] != sub):
                raise self.exceptions.ConditionalCheckFailedException()
            u['sub'] = sub
            return {}
        t = self.talks.get(Key['slug']['S'])
        if not t:
            raise self.exceptions.ConditionalCheckFailedException()
        for k, v in ExpressionAttributeValues.items():
            t[k[1:]] = v
        return {}

    def put_item(self, TableName, Item, **_):
        (self.logos if TableName == 'logos' else self.talks)[Item['slug']['S']] = Item

    def scan(self, TableName, **_):
        return {'Items': list(self.talks.values())}

    def query(self, TableName, ExpressionAttributeValues, **_):
        slug = ExpressionAttributeValues[':t']['S']
        return {'Items': [{'email': {'S': e}, 'created_at': {'N': '1'}} for e in self.signups.get(slug, [])]}

    def batch_write_item(self, RequestItems):
        for r in next(iter(RequestItems.values())):
            k = r['DeleteRequest']['Key']
            self.signups[k['talk']['S']].remove(k['email']['S'])
        return {}

    def delete_item(self, TableName, Key):
        (self.logos if TableName == 'logos' else self.talks).pop(Key['slug']['S'], None)


def talk_item(slug, host=None):
    item = {'slug': {'S': slug}, 'title': {'S': slug}, 'created_at': {'N': '1'}, 'closes_at': {'N': '9999999999'},
            'open': {'BOOL': True}, 'count': {'N': '0'}, 'cap': {'N': '10'}}
    if host:
        item['host'] = {'S': host}
    return item


class HostsTest(unittest.TestCase):
    def setUp(self):
        eq._verified_tokens.clear()
        eq._members.clear()
        self.db = FakeDb()
        self.db.users = {'sam@example.com': {'tools': ['nutrition', 'talks']},
                         'pat@example.com': {'tools': ['nutrition']},
                         'off@example.com': {'tools': ['talks'], 'disabled': True}}
        self.db.talks = {'old-talk': talk_item('old-talk'), 'sams-talk': talk_item('sams-talk', 's-1'),
                         'owners-new': talk_item('owners-new', 'o-1')}
        self.db.signups = {'sams-talk': ['a@x.com'], 'old-talk': ['b@x.com']}
        ids = {'owner@example.com': 'o-1', 'sam@example.com': 's-1', 'pat@example.com': 'p-1',
               'off@example.com': 'f-1', 'who@example.com': 'w-1', 'sam-other': 's-2'}

        def verify(tok):
            email = 'sam@example.com' if tok == 'sam-other' else tok
            return {'email': email, 'sub': ids[tok], 'exp': 4102444800, 'iat': 1000}
        mock.patch.object(eq, 'verify_google_token', side_effect=verify).start()
        real = eq.DynamoStore.__new__(eq.DynamoStore)
        real.db = self.db
        mock.patch.object(eq, 'store', real).start()
        mock.patch.object(eq, 'USERS_TABLE', 'users').start()
        mock.patch.object(eq, 'TALKS_TABLE', 'talks').start()
        mock.patch.object(eq, 'SIGNUPS_TABLE', 'signups').start()
        mock.patch.object(eq, 'LOGOS_TABLE', 'logos').start()
        self.addCleanup(mock.patch.stopall)

    def call(self, who, method='GET', params=None, body=None):
        event = {'rawPath': '/talks', 'requestContext': {'http': {'method': method}},
                 'headers': {'authorization': 'Bearer ' + who}, 'queryStringParameters': params,
                 'body': json.dumps(body) if body is not None else None}
        res = eq.lambda_handler(event, None)
        return res['statusCode'], json.loads(res['body'])

    def slugs(self, who):
        return sorted(t['slug'] for t in self.call(who)[1]['talks'])

    def test_hosts_and_the_public_form_count_and_being_refused_does_not(self):
        eq._last_use_saved.clear()
        for who in ('sam@example.com', 'pat@example.com', 'off@example.com', 'owner@example.com'):
            self.call(who)
        self.assertEqual(self.db.calls, ['tool:talks', 'sam@example.com', 'tool:talks', 'owner@example.com'])
        eq.lambda_handler({'rawPath': '/signup', 'requestContext': {'http': {'method': 'GET'}}, 'queryStringParameters': {'t': 'sams-talk'}}, None)
        self.assertEqual(self.db.calls[4:], ['tool:talks'])   # nobody's name with it

    def test_each_host_lists_only_their_own(self):
        self.assertEqual(self.slugs('owner@example.com'), ['old-talk', 'owners-new'])   # + talks from before hosts
        self.assertEqual(self.slugs('sam@example.com'), ['sams-talk'])

    def test_someone_elses_talk_is_not_found(self):
        for who, slug in (('sam@example.com', 'old-talk'), ('sam@example.com', 'owners-new'),
                          ('owner@example.com', 'sams-talk')):
            self.assertEqual(self.call(who, params={'t': slug})[0], 404)
            self.assertEqual(self.call(who, 'POST', body={'action': 'update', 't': slug, 'open': False})[0], 404)
            self.assertEqual(self.call(who, 'POST', body={'action': 'delete', 't': slug})[0], 404)
        self.assertIn('sams-talk', self.db.talks)
        self.assertEqual(self.db.signups['sams-talk'], ['a@x.com'])

    def test_host_sees_their_signups(self):
        status, body = self.call('sam@example.com', params={'t': 'sams-talk'})
        self.assertEqual((status, [r['email'] for r in body['signups']]), (200, ['a@x.com']))

    def test_new_talk_belongs_to_its_creator(self):
        status, body = self.call('sam@example.com', 'POST', body={'action': 'create', 'title': 'Hello'})
        self.assertEqual(status, 200)
        self.assertEqual(self.db.talks[body['talk']['slug']]['host'], {'S': 's-1'})
        self.assertNotIn(body['talk']['slug'], self.slugs('owner@example.com'))

    def test_who_may_host(self):
        self.assertEqual(self.call('pat@example.com')[0], 403)                 # invited, but not to talks
        self.assertNotIn('signed_out', self.call('pat@example.com')[1])        # their tools session is fine
        for who in ('who@example.com', 'off@example.com'):                    # not invited / disabled
            status, body = self.call(who)
            self.assertEqual((status, body.get('signed_out')), (403, True))

    def signup(self, slug, email='new@x.com'):
        def call(method, params=None, body=None):
            res = eq.lambda_handler({'rawPath': '/signup', 'requestContext': {'http': {'method': method}},
                                     'queryStringParameters': params, 'body': json.dumps(body)}, None)
            return res['statusCode'], json.loads(res['body'])
        with mock.patch.dict(eq._stored, TICKET_SECRET='x'), mock.patch.object(eq, 'MIN_FILL_SECONDS', 0), \
                mock.patch.object(eq.store, 'add_signup', return_value='added', create=True) as add:
            is_open = call('GET', {'t': slug})[1]['open']
            ticket = eq.make_ticket(slug, int(time.time()))
            return is_open, call('POST', body={'t': slug, 'email': email, 'ticket': ticket})[0], add.called

    def logo(self, who, image, slug='sams-talk'):
        image = base64.b64encode(image).decode() if isinstance(image, bytes) else image
        return self.call(who, 'POST', body={'action': 'logo', 't': slug, 'image': image})

    def form(self, slug):
        with mock.patch.dict(eq._stored, TICKET_SECRET='x'):
            res = eq.lambda_handler({'rawPath': '/signup', 'requestContext': {'http': {'method': 'GET'}},
                                     'queryStringParameters': {'t': slug}}, None)
        return json.loads(res['body'])

    def test_logo_shows_on_the_form_and_comes_off(self):
        self.assertNotIn('logo', self.form('sams-talk'))
        for head, kind in ((b'\x89PNG\r\n\x1a\n', 'png'), (b'\xff\xd8\xff', 'jpeg'), (b'RIFF1234WEBP', 'webp')):
            status, body = self.logo('sam@example.com', head + b'...')
            self.assertEqual((status, body['logo'].split(';')[0]), (200, f'data:image/{kind}'))
            self.assertEqual(self.form('sams-talk')['logo'], body['logo'])
        self.assertEqual(self.call('sam@example.com', params={'t': 'sams-talk'})[1]['logo'], body['logo'])
        self.assertEqual(self.call('sam@example.com', params={'export': '1'})[1]['talks'][0]['logo'], body['logo'])
        self.assertEqual(self.logo('sam@example.com', '')[0], 200)
        self.assertNotIn('logo', self.form('sams-talk'))

    def test_logo_refusals(self):
        png = b'\x89PNG\r\n\x1a\n'
        self.assertEqual(self.logo('sam@example.com', png + bytes(eq.MAX_LOGO_BYTES - len(png)))[0], 200)   # the most
        self.db.logos.clear()
        for bad in (png + bytes(eq.MAX_LOGO_BYTES), b'<svg onload="x()"/>', b'GIF89a', 'not base64!', 7, ['x']):
            self.assertEqual(self.logo('sam@example.com', bad)[0], 400)
        self.assertEqual(self.logo('sam@example.com', png, 'old-talk')[0], 404)    # someone else's talk
        self.assertEqual(self.logo('pat@example.com', png)[0], 403)
        self.assertEqual(self.db.logos, {})

    def test_ticket_secret_comes_from_ssm_once_and_never_empty(self):
        ssm = mock.Mock(**{'get_parameter.return_value': {'Parameter': {'Value': 'from-ssm'}}})
        env = {'TICKET_SECRET': '', 'TICKET_SECRET_PARAM': '/setsuna/generated/talks-ticket-secret'}
        with mock.patch.dict(eq._stored, clear=True), mock.patch.dict(eq.os.environ, env), mock.patch('boto3.client', return_value=ssm):
            ticket = eq.make_ticket('a-talk', 1000)
            self.assertTrue(eq.ticket_ok('a-talk', ticket, 1010))
            ssm.get_parameter.assert_called_once_with(Name=env['TICKET_SECRET_PARAM'], WithDecryption=True)
            eq._stored.clear()
            ssm.get_parameter.side_effect = OSError
            res = eq.lambda_handler({'rawPath': '/signup', 'requestContext': {'http': {'method': 'GET'}},
                                     'queryStringParameters': {'t': 'sams-talk'}}, None)
            self.assertEqual(res['statusCode'], 500)

    def test_the_form_works_when_the_logo_cannot_be_read(self):
        with mock.patch.object(eq.store, 'get_logo', side_effect=RuntimeError, create=True):
            self.assertTrue(self.form('sams-talk')['open'])

    def test_deleting_takes_the_logo_too(self):
        png = b'\x89PNG\r\n\x1a\n'
        self.logo('sam@example.com', png)
        self.call('sam@example.com', 'POST', body={'action': 'delete', 't': 'sams-talk'})
        self.assertEqual(self.db.logos, {})

    def test_export_is_only_their_own_talks_with_their_lists(self):
        status, body = self.call('sam@example.com', params={'export': '1'})
        self.assertEqual((status, [(t['slug'], [s['email'] for s in t['signups']]) for t in body['talks']]),
                         (200, [('sams-talk', ['a@x.com'])]))

    def test_delete_all_needs_confirming_and_leaves_others_alone(self):
        self.assertEqual(self.call('sam@example.com', 'POST', body={'action': 'delete_all_data'})[0], 400)
        self.assertIn('sams-talk', self.db.talks)
        self.assertEqual(self.call('sam@example.com', 'POST', body={'action': 'delete_all_data', 'confirm': 'delete'})[0], 200)
        self.assertEqual(sorted(self.db.talks), ['old-talk', 'owners-new'])
        self.assertEqual(self.db.signups, {'sams-talk': [], 'old-talk': ['b@x.com']})

    def test_after_access_ends_only_download_and_delete_are_open(self):
        self.call('sam@example.com')
        self.db.users['sam@example.com']['tools'] = ['nutrition']
        eq._members.clear()
        status, body = self.call('sam@example.com')
        self.assertEqual((status, body['no_access'], body['can_export'], body['can_delete']), (403, True, True, True))
        for body in ({'action': 'create', 'title': 'More'}, {'action': 'update', 't': 'sams-talk', 'days': 9},
                     {'action': 'delete', 't': 'sams-talk'}):
            self.assertEqual(self.call('sam@example.com', 'POST', body=body)[0], 403)
        self.assertEqual(self.call('sam@example.com', params={'t': 'sams-talk'})[0], 403)
        self.assertEqual(self.call('sam@example.com', params={'export': '1'})[1]['talks'][0]['slug'], 'sams-talk')
        self.assertEqual(self.call('sam@example.com', 'POST', body={'action': 'delete_all_data', 'confirm': 'delete'})[0], 200)
        self.assertNotIn('sams-talk', self.db.talks)
        self.assertEqual(self.call('sam@example.com', params={'export': '1'})[0], 404)
        self.assertEqual(self.call('off@example.com', params={'export': '1'})[0], 403)   # disabled: nothing

    def test_sign_ups_stop_when_the_hosts_access_ends(self):
        self.assertEqual(self.signup('sams-talk'), (True, 200, True))     # no host_email yet: as before
        self.call('sam@example.com')                                      # opening the tool fills it in
        self.assertEqual(self.db.talks['sams-talk']['host_email'], {'S': 'sam@example.com'})
        self.assertEqual(self.signup('sams-talk'), (True, 200, True))
        for change in ({'tools': ['nutrition']}, {'disabled': True}):
            with mock.patch.dict(self.db.users['sam@example.com'], change):
                eq._members.clear()
                self.assertEqual(self.signup('sams-talk'), (False, 410, False))
        eq._members.clear()
        self.assertEqual(self.signup('sams-talk'), (True, 200, True))     # access is back
        self.call('owner@example.com')
        self.assertEqual(self.signup('owners-new'), (True, 200, True))    # owners need no invite

    def test_account_binding_and_signout(self):
        self.call('sam@example.com')
        self.assertEqual(self.db.users['sam@example.com']['sub'], 's-1')
        eq._members.clear()
        self.assertEqual(self.call('sam-other')[0], 403)                       # same email, other Google account
        self.db.users['sam@example.com']['tokens_after'] = 2000                # manage_users.py signout
        eq._members.clear()
        status, body = self.call('sam@example.com')
        self.assertEqual((status, body.get('signed_out')), (401, True))


class SessionTest(HostsTest):
    """The tools' 30-day sign-in on /talks (see "tool session" in email_query.py)."""
    SECRET = 's' * 48

    def setUp(self):
        super().setUp()
        mock.patch.object(eq, 'session_secret', return_value=self.SECRET).start()

    def session(self, email, sub, **over):
        now = int(time.time())
        c = dict({'iss': eq.SESSION_ISSUER, 'aud': eq.SESSION_AUDIENCE, 'sub': sub, 'email': email,
                  'iat': now, 'exp': now + 30 * 86400, 'auth_time': now}, **over)
        return jwt.encode(c, self.SECRET, algorithm='HS256')

    def raw(self, tok):
        event = {'rawPath': '/talks', 'requestContext': {'http': {'method': 'GET'}},
                 'headers': {'authorization': 'Bearer ' + tok}}
        return eq.lambda_handler(event, None)

    def test_a_host_gets_a_session_and_can_use_it(self):
        now = int(time.time())
        eq.verify_google_token.side_effect = lambda t: {'email': 'sam@example.com', 'sub': 's-1', 'name': 'Sam',
                                                        'exp': now + 3600, 'iat': now}
        res = self.raw('google-token')
        tok = res['headers'][eq.SESSION_HEADER]
        eq.verify_google_token.side_effect = AssertionError('Google token checked')
        self.assertEqual(self.raw(tok)['statusCode'], 200)

    def test_one_from_the_tools_works_here(self):
        self.assertEqual(self.raw(self.session('sam@example.com', 's-1'))['statusCode'], 200)

    def test_refused_and_revoked_the_same_as_before(self):
        res = self.raw(self.session('pat@example.com', 'p-1'))   # invited, but not to talks
        self.assertEqual(res['statusCode'], 403)
        self.assertNotIn(eq.SESSION_HEADER, res['headers'])
        self.assertEqual(self.raw(self.session('off@example.com', 'f-1'))['statusCode'], 403)
        self.db.users['sam@example.com'].update(sub='s-1', tokens_after=int(time.time()) - 60)
        now = int(time.time())
        res = self.raw(self.session('sam@example.com', 's-1', iat=now, auth_time=now - 86400))
        self.assertEqual((res['statusCode'], json.loads(res['body']).get('signed_out')), (401, True))

    def test_forged_is_401(self):
        tok = jwt.encode({'iss': eq.SESSION_ISSUER, 'aud': eq.SESSION_AUDIENCE, 'sub': 'o-1',
                          'email': 'owner@example.com', 'iat': 1, 'exp': 4102444800, 'auth_time': int(time.time())},
                         'x' * 48, algorithm='HS256')
        self.assertEqual(self.raw(tok)['statusCode'], 401)


if __name__ == '__main__':
    unittest.main()
