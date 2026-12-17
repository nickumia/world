"""Google sign-in on /talks (#189): python3 -m unittest test_talks_signin.py

Real RS256 tokens from a throwaway key; Google's key set is faked.
"""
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
    return eq.authenticate({'headers': {'authorization': 'Bearer ' + tok}})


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


if __name__ == '__main__':
    unittest.main()
