"""Per-user nutrition storage: python3 -m unittest discover -p 'test_*.py' (in infra/lifegrowth)

S3 is faked, including ETag-conditional writes (If-Match / If-None-Match).
"""
import hashlib
import io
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

OWNER = {'email': 'owner@example.com', 'sub': '111', 'name': 'Owner', 'role': 'owner', 'tools': list(lf.TOOLS)}
SAM = {'email': 'sam@example.com', 'sub': '222', 'name': 'Sam', 'role': 'member', 'tools': ['nutrition']}
KNOWLEDGE = {
    'items': [{'id': 'tofu', 'name': 'Tofu', 'unit': 'piece', 'nutrients': {'protein_g': 11, 'oxalate_mg': 13}}],
    'targets': {'protein_g': {'min': 90, 'max': 120, 'notes': 'p'}, 'oxalate_mg': {'max': 50, 'notes': 'o'}, 'fiber_g': {'min': 30}},
    'reference': '',
}


def _err(code, status):
    return ClientError({'Error': {'Code': code}, 'ResponseMetadata': {'HTTPStatusCode': status}}, 'op')


class FakeS3:
    def __init__(self):
        self.objects = {}            # key -> bytes
        self.race = []               # callables run just before the next put (simulate another writer)
        self.puts = []

    def etag(self, key):
        return '"' + hashlib.md5(self.objects[key]).hexdigest() + '"'

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise _err('NoSuchKey', 404)
        return {'Body': io.BytesIO(self.objects[Key]), 'ETag': self.etag(Key)}

    def put_object(self, Bucket, Key, Body, ContentType=None, IfMatch=None, IfNoneMatch=None):
        pending, self.race = self.race, []   # run what was queued before this put (each may queue the next)
        for fn in pending:
            fn()
        if IfNoneMatch == '*' and Key in self.objects:
            raise _err('PreconditionFailed', 412)
        if IfMatch is not None and (Key not in self.objects or self.etag(Key) != IfMatch):
            raise _err('PreconditionFailed', 412)
        self.objects[Key] = Body.encode() if isinstance(Body, str) else Body
        self.puts.append(Key)
        return {'ETag': self.etag(Key)}

    def doc(self, key):
        return json.loads(self.objects[key])


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.s3 = FakeS3()
        self.s3.objects[lf.KNOWLEDGE_FILE] = json.dumps(KNOWLEDGE).encode()
        for p in (mock.patch.object(lf, 's3', self.s3),):
            p.start()
            self.addCleanup(p.stop)

    def post(self, user, body):
        return lf.handle_nutrition({'httpMethod': 'POST', 'body': json.dumps(body)}, {}, user)

    def get(self, user, export=False):
        ev = {'httpMethod': 'GET', 'queryStringParameters': {'export': '1'} if export else None}
        r = lf.handle_nutrition(ev, {}, user)
        return r['statusCode'], json.loads(r['body'])

    def log(self, user, servings=2, date='2026-12-10'):
        return self.post(user, {'action': 'log', 'date': date, 'item_id': 'tofu', 'servings': servings, 'at': None})

    # -- isolation
    def test_each_user_writes_only_their_own_object(self):
        self.assertEqual(self.log(SAM)['statusCode'], 200)
        self.assertEqual(self.s3.puts, ['users/222/nutrition.json'])
        _, owner_view = self.get(OWNER)
        self.assertEqual(owner_view['days'], {})
        _, sam_view = self.get(SAM)
        self.assertEqual(sam_view['days']['2026-12-10']['entries']['tofu']['servings'], 2)

    def test_request_cannot_pick_the_file(self):
        body = {'action': 'log', 'date': '2026-12-10', 'item_id': 'tofu', 'servings': 1, 'key': 'users/111/nutrition.json', 'sub': '111', 'user': '111'}
        self.post(SAM, body)
        self.assertNotIn('users/111/nutrition.json', self.s3.objects)
        self.assertIn('users/222/nutrition.json', self.s3.objects)

    def test_bad_account_id_is_refused(self):
        evil = dict(SAM, sub='../111')
        self.assertEqual(self.log(evil)['statusCode'], 500)
        self.assertEqual(self.s3.puts, [])

    def test_owner_legacy_file_never_reaches_members(self):
        self.s3.objects[lf.NUTRITION_FILE] = json.dumps({'days': {'2026-12-01': {'entries': {}, 'note': 'private'}}}).encode()
        _, view = self.get(SAM)
        self.assertEqual(view['days'], {})
        self.assertNotIn('users/222/nutrition.json', self.s3.objects)   # GET alone creates nothing for members

    # -- migration
    def test_owner_migrates_once_and_legacy_stays(self):
        legacy = {'days': {'2026-12-01': {'entries': {}, 'note': 'hi'}}, 'profile': {'weight_lb': 150}, 'items': ['old']}
        self.s3.objects[lf.NUTRITION_FILE] = json.dumps(legacy).encode()
        _, view = self.get(OWNER)
        self.assertEqual(view['days']['2026-12-01']['note'], 'hi')
        self.assertEqual(view['profile'], {'weight_lb': 150})
        saved = self.s3.doc('users/111/nutrition.json')
        self.assertEqual(saved['metadata']['migrated_from'], lf.NUTRITION_FILE)
        self.assertTrue(saved['settings']['modules']['stones'])
        self.assertNotIn('items', saved)
        self.assertEqual(json.loads(self.s3.objects[lf.NUTRITION_FILE]), legacy)   # untouched
        self.log(OWNER)
        self.get(OWNER)
        self.assertEqual(self.s3.puts.count('users/111/nutrition.json'), 2)          # migrate + log, no re-migration

    # -- defaults and settings
    def test_new_member_gets_defaults_without_stones(self):
        _, view = self.get(SAM)
        self.assertEqual(view['modules'], {'stones': False})
        self.assertNotIn('oxalate_mg', view['targets'])
        self.assertEqual(view['targets']['protein_g']['min'], 90)

    def test_owner_overrides_apply_on_top_of_defaults(self):
        self.log(OWNER)
        key = 'users/111/nutrition.json'
        d = self.s3.doc(key)
        d['settings']['targets'] = {'fiber_g': {'min': 25}, 'protein_g': {'min': 'lots'}, 'made_up': {'min': 1}}
        self.s3.objects[key] = json.dumps(d).encode()
        _, view = self.get(OWNER)
        self.assertEqual(view['targets']['fiber_g']['min'], 25)
        self.assertEqual(view['targets']['protein_g']['min'], 90)    # non-numeric override ignored
        self.assertNotIn('made_up', view['targets'])
        self.assertIn('oxalate_mg', view['targets'])                 # stones on for the owner

    # -- concurrent saves
    def test_clash_rereads_and_keeps_both_changes(self):
        self.log(SAM, servings=1, date='2026-12-10')
        def other_device():   # another save lands between this request's read and write
            d = self.s3.doc('users/222/nutrition.json')
            d['days']['2026-12-11'] = {'entries': {}, 'note': 'from phone'}
            self.s3.objects['users/222/nutrition.json'] = json.dumps(d).encode()
        self.s3.race.append(other_device)
        r = self.log(SAM, servings=3, date='2026-12-10')
        self.assertEqual(r['statusCode'], 200)
        saved = self.s3.doc('users/222/nutrition.json')
        self.assertEqual(saved['days']['2026-12-11']['note'], 'from phone')
        self.assertEqual(saved['days']['2026-12-10']['entries']['tofu']['servings'], 3)
        events = saved['days']['2026-12-10']['entries']['tofu']['events']
        self.assertEqual(sum(e['servings'] for e in events), 3)

    def test_two_first_saves_dont_clobber(self):
        def other_first_save():
            self.s3.objects['users/222/nutrition.json'] = json.dumps({'days': {'2026-12-09': {'entries': {}, 'note': 'first'}}}).encode()
        self.s3.race.append(other_first_save)
        self.assertEqual(self.log(SAM)['statusCode'], 200)
        saved = self.s3.doc('users/222/nutrition.json')
        self.assertEqual(saved['days']['2026-12-09']['note'], 'first')
        self.assertIn('2026-12-10', saved['days'])

    def test_endless_clash_gives_409_not_a_lost_write(self):
        self.log(SAM)
        def always():
            d = self.s3.doc('users/222/nutrition.json')
            d['metadata']['n'] = d['metadata'].get('n', 0) + 1
            self.s3.objects['users/222/nutrition.json'] = json.dumps(d).encode()
            self.s3.race.append(always)
        self.s3.race.append(always)
        self.assertEqual(self.log(SAM, servings=5)['statusCode'], 409)
        self.s3.race.clear()

    # -- export and delete
    def test_export_is_only_your_own_file(self):
        self.log(SAM)
        code, data = self.get(SAM, export=True)
        self.assertEqual(code, 200)
        self.assertEqual(set(data), {'version', 'days', 'profile', 'settings', 'metadata'})
        self.assertNotIn('items', data)

    def test_delete_needs_confirmation_and_resets(self):
        self.log(SAM)
        self.assertEqual(self.post(SAM, {'action': 'delete_all_data'})['statusCode'], 400)
        self.assertEqual(self.post(SAM, {'action': 'delete_all_data', 'confirm': 'delete my data'})['statusCode'], 200)
        saved = self.s3.doc('users/222/nutrition.json')
        self.assertEqual(saved['days'], {})
        self.assertIn('reset_at', saved['metadata'])

    def test_owner_delete_does_not_bring_back_legacy(self):
        self.s3.objects[lf.NUTRITION_FILE] = json.dumps({'days': {'2026-12-01': {'entries': {}, 'note': 'old'}}}).encode()
        self.get(OWNER)
        self.post(OWNER, {'action': 'delete_all_data', 'confirm': 'delete my data'})
        _, view = self.get(OWNER)
        self.assertEqual(view['days'], {})

    def test_old_boto3_falls_back_to_headers(self):
        # A real (offline) client whose put_object rejects the new parameters,
        # like an older boto3: the fallback must put If-Match on the wire, once.
        import boto3
        from botocore.awsrequest import AWSResponse
        from botocore.exceptions import ParamValidationError
        client = boto3.client('s3', region_name='us-east-1', aws_access_key_id='x', aws_secret_access_key='x')
        sent = []
        def fake_send(request, **_):
            sent.append({k: (v.decode() if isinstance(v, bytes) else v) for k, v in request.headers.items()})
            return AWSResponse(request.url, 200, {'ETag': '"new"'}, mock.Mock(stream=lambda: iter([b''])))
        client.meta.events.register('before-send.s3.PutObject', fake_send)
        real_put = client.put_object
        def old_put(**kw):
            if 'IfMatch' in kw or 'IfNoneMatch' in kw:
                raise ParamValidationError(report='Unknown parameter in input: "IfMatch"')
            return real_put(**kw)
        client.put_object = old_put
        with mock.patch.object(lf, 's3', client):
            etag = lf._write('users/222/nutrition.json', lf._blank_doc(SAM), '"abc"')
            lf._write('users/222/nutrition.json', lf._blank_doc(SAM), None)
            client.put_object(Bucket='bucket', Key='other', Body=b'x')
        self.assertEqual(etag, '"new"')
        self.assertEqual(sent[0].get('If-Match'), '"abc"')
        self.assertEqual(sent[1].get('If-None-Match'), '*')
        self.assertNotIn('If-Match', sent[2])          # the hook was removed afterwards
        self.assertNotIn('If-None-Match', sent[2])

    def test_bad_action_writes_nothing(self):
        self.assertEqual(self.post(SAM, {'action': 'log', 'date': 'nope', 'item_id': 'tofu', 'servings': 1})['statusCode'], 400)
        self.assertEqual(self.s3.puts, [])


if __name__ == '__main__':
    unittest.main()
