"""Google ID token checks in the tools lambda (#189):
python3 -m unittest infra/lifegrowth/test_google_token.py

Real RS256 tokens signed with a throwaway key; Google's key set is faked,
so nothing is fetched.
"""
import base64
import hashlib
import hmac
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
os.environ.update({'GOOGLE_CLIENT_ID': 'client', 'OWNER_EMAILS': 'owner@example.com', 'USERS_TABLE': 'users', 'S3_BUCKET_NAME': 'bucket'})
import lambda_function as lf  # noqa: E402

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwks(*pairs):
    out = []
    for kid, key in pairs:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        out.append(dict(jwk, kid=kid, alg='RS256', use='sig'))
    return {'keys': out}


def claims(**over):
    now = int(time.time())
    c = {'iss': 'https://accounts.google.com', 'aud': 'client', 'sub': '1234', 'email': 'Sam@Example.com',
         'email_verified': True, 'name': 'Sam', 'iat': now, 'exp': now + 3600}
    c.update(over)
    return {k: v for k, v in c.items() if v is not None}


def token(key=KEY, kid='k1', alg='RS256', **over):
    return jwt.encode(claims(**over), key, algorithm=alg, headers={'kid': kid})


class GoogleTokenTest(unittest.TestCase):
    def setUp(self):
        self.client = jwt.PyJWKClient(lf.GOOGLE_CERTS_URL, cache_jwk_set=True, lifespan=3600)
        self.fetch = mock.patch.object(self.client, 'fetch_data', return_value=jwks(('k1', KEY))).start()
        mock.patch.object(lf, '_google_keys', self.client).start()
        self.addCleanup(mock.patch.stopall)

    def test_valid_token(self):
        ident = lf.verify_google_token(token())
        self.assertEqual(ident['email'], 'sam@example.com')
        self.assertEqual(ident['sub'], '1234')
        self.assertIsInstance(ident['iat'], int)

    def test_refused(self):
        now = int(time.time())
        cases = {
            'other audience': token(aud='someone-else'),
            'other issuer': token(iss='https://evil.example.com'),
            'expired': token(iat=now - 7200, exp=now - 3600),
            'issued in the future': token(iat=now + 3600),
            'email not verified': token(email_verified=False),
            'no email': token(email=None),
            'no iat': token(iat=None),
            'signed by another key': token(key=OTHER_KEY),
            'unknown key id': token(kid='nope'),
            'garbage': 'not.a.token',
            'empty': '',
        }
        for name, tok in cases.items():
            with self.subTest(name):
                self.assertIsNone(lf.verify_google_token(tok))

    def test_alg_none_and_hmac_confusion_are_refused(self):
        unsigned = jwt.encode(claims(), None, algorithm='none', headers={'kid': 'k1'})
        self.assertIsNone(lf.verify_google_token(unsigned))
        # HS256 "signed" with the public key's bytes: the classic confusion attack
        # (built by hand: PyJWT won't sign with a key that looks like a JWK)
        b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b'=').decode()
        public = jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()).encode()
        signed = b64(json.dumps({'alg': 'HS256', 'typ': 'JWT', 'kid': 'k1'}).encode()) + '.' + b64(json.dumps(claims()).encode())
        hs = signed + '.' + b64(hmac.new(public, signed.encode(), hashlib.sha256).digest())
        self.assertIsNone(lf.verify_google_token(hs))

    def test_keys_are_cached_and_refetched_for_a_new_key_id(self):
        lf.verify_google_token(token())
        lf.verify_google_token(token())
        self.assertEqual(self.fetch.call_count, 1)
        self.fetch.return_value = jwks(('k1', KEY), ('k2', OTHER_KEY))   # Google rotated
        self.assertIsNotNone(lf.verify_google_token(token(key=OTHER_KEY, kid='k2')))
        self.assertEqual(self.fetch.call_count, 2)

    def test_without_pyjwt_sign_in_is_503(self):
        with mock.patch.object(lf, 'jwt', None), mock.patch.object(lf, '_google_keys', None):
            lf._verified_tokens.clear()
            _, denied = lf.authenticate({'headers': {'Authorization': 'Bearer ' + token()}})
        self.assertEqual(denied[0], 503)

    def test_keys_unreachable_is_503_not_401(self):
        self.fetch.side_effect = jwt.PyJWKClientConnectionError('down')
        lf._verified_tokens.clear()
        user, denied = lf.authenticate({'headers': {'Authorization': 'Bearer ' + token()}})
        self.assertIsNone(user)
        self.assertEqual(denied[0], 503)


if __name__ == '__main__':
    unittest.main()
