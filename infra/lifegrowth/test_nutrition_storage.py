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
    'items': [{'id': 'tofu', 'name': 'Tofu', 'unit': 'piece', 'nutrients': {'protein_g': 11, 'oxalate_mg': 13}},
              {'id': 'milk', 'name': 'Milk', 'unit': 'cup', 'nutrients': {'calcium_mg': 300, 'fluid_oz': 8}}],
    'targets': {'protein_g': {'min': 90, 'max': 120, 'notes': 'p'}, 'oxalate_mg': {'max': 50, 'notes': 'o'}, 'fiber_g': {'min': 30}},
    'reference': '# notes',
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


class Base(unittest.TestCase):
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


class StorageTest(Base):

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
        self.assertNotIn('oxalate_mg', view['tracked'])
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
        self.assertNotIn('oxalate_mg', view['targets'])              # a new file has no modules on, owner or not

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
        self.assertEqual(self.post(SAM, {'action': 'delete_all_data', 'confirm': 'delete'})['statusCode'], 200)
        saved = self.s3.doc('users/222/nutrition.json')
        self.assertEqual(saved['days'], {})
        self.assertIn('reset_at', saved['metadata'])

    def test_owner_delete_does_not_bring_back_legacy(self):
        self.s3.objects[lf.NUTRITION_FILE] = json.dumps({'days': {'2026-12-01': {'entries': {}, 'note': 'old'}}}).encode()
        self.get(OWNER)
        self.post(OWNER, {'action': 'delete_all_data', 'confirm': 'delete'})
        _, view = self.get(OWNER)
        self.assertEqual(view['days'], {})

    def test_bad_action_writes_nothing(self):
        self.assertEqual(self.post(SAM, {'action': 'log', 'date': 'nope', 'item_id': 'tofu', 'servings': 1})['statusCode'], 400)
        self.assertEqual(self.s3.puts, [])



class MealSettingsNotesTest(Base):
    AT = '2026-12-10T13:00:00Z'

    def meal(self, items, at=AT, date='2026-12-10'):
        r = self.post(OWNER, {'action': 'log_meal', 'date': date, 'at': at, 'items': items})
        return r['statusCode'], json.loads(r['body'])

    def test_past_meal_is_one_save_with_one_time(self):
        self.log(OWNER, servings=1)                       # an untimed tofu already logged
        puts = len(self.s3.puts)
        code, body = self.meal([{'item_id': 'tofu', 'servings': 2}, {'item_id': 'milk', 'servings': 1}])
        self.assertEqual(code, 200)
        self.assertEqual(len(self.s3.puts), puts + 1)
        e = body['days']['2026-12-10']['entries']
        self.assertEqual(e['tofu']['servings'], 3)        # added, not replaced
        self.assertEqual(e['tofu']['events'][-1], {'at': self.AT, 'servings': 2})
        self.assertEqual(e['milk']['events'], [{'at': self.AT, 'servings': 1}])

    def test_past_meal_needs_a_time_and_known_foods(self):
        self.assertEqual(self.meal([{'item_id': 'tofu', 'servings': 1}], at=None)[0], 400)
        self.assertEqual(self.meal([{'item_id': 'nope', 'servings': 1}])[0], 400)
        self.assertEqual(self.meal([])[0], 400)
        self.assertEqual(self.meal([{'item_id': 'tofu', 'servings': 0}])[0], 400)

    def test_past_meal_over_the_daily_cap_changes_nothing(self):
        self.log(OWNER, servings=45)
        code, body = self.meal([{'item_id': 'milk', 'servings': 1}, {'item_id': 'tofu', 'servings': 10}])
        self.assertEqual(code, 400)
        self.assertIn('Tofu', body['error'])
        saved = self.s3.doc(lf.user_doc_key(OWNER))['days']['2026-12-10']['entries']
        self.assertNotIn('milk', saved)

    def test_settings_save_and_come_back(self):
        r = self.post(SAM, {'action': 'save_settings', 'ui': {'chart': ['protein_g', 'fiber_g'], 'past_meals': True}})
        self.assertEqual(r['statusCode'], 200)
        self.assertEqual(self.get(SAM)[1]['ui'], {'chart': ['protein_g', 'fiber_g'], 'past_meals': True})
        self.post(SAM, {'action': 'save_settings', 'ui': {'past_meals': False}})   # only what's sent changes
        self.assertEqual(self.get(SAM)[1]['ui'], {'chart': ['protein_g', 'fiber_g'], 'past_meals': False})

    def test_bad_settings_are_refused(self):
        for ui in ({'chart': []}, {'chart': ['x'] * 9}, {'chart': ['Bad Key']}, {'past_meals': 'yes'}, {}):
            self.assertEqual(self.post(SAM, {'action': 'save_settings', 'ui': ui})['statusCode'], 400, ui)

    def test_reference_notes_are_the_owners_only(self):
        self.assertNotIn('reference', self.get(OWNER)[1])
        self.assertTrue(self.get(OWNER)[1]['owner'])
        self.assertFalse(self.get(SAM)[1]['owner'])
        notes = lambda u: lf.handle_nutrition({'httpMethod': 'GET', 'queryStringParameters': {'notes': '1'}}, {}, u)
        self.assertEqual(json.loads(notes(OWNER)['body'])['reference'], '# notes')
        r = notes(SAM)
        self.assertEqual(r['statusCode'], 200)
        self.assertNotIn('reference', json.loads(r['body']))


# The knowledge file as the build writes it now (layers: general -> base ->
# modules -> goals -> the person's own).
LAYERED = {
    'items': KNOWLEDGE['items'],
    'targets': {'protein_g': {'min_per_lb': 0.55, 'max_per_lb': 0.7, 'notes': 'general'},
                'sodium_mg': {'max': 2300, 'notes': 's'}, 'fiber_g': {'min': 30, 'notes': 'f'},
                'vitamin_c_mg': {'min': 80, 'max': 2000, 'notes': 'c'}, 'omega3_mg': {'min': 250, 'max': 3000, 'notes': 'o3'},
                'fluid_oz': {'min': 85, 'notes': 'fl'}},
    'modules': {'stones': {'label': 'Kidney stones', 'about': 'a', 'targets': {'oxalate_mg': {'max': 50, 'covered_ca_ox': 4, 'notes': 'ox'},
                                                                              'ca_ox_ratio': {'notes': 'r'}}},
                'muscle': {'label': 'Muscle', 'about': 'b'}},
    'presets': {'bases': {'man': {'label': 'Adult man', 'targets': {'fiber_g': {'min': 38}, 'fluid_oz': {'min': 100}}},
                          'woman': {'label': 'Adult woman', 'targets': {'fiber_g': {'min': 25}}}},
                'goals': {'muscle': {'label': 'Build muscle', 'modules': ['muscle'], 'targets': {'protein_g': {'min_per_lb': 0.65, 'max_per_lb': 0.85, 'notes': 'grow'}}},
                          'low_sodium': {'label': 'Lower sodium', 'modules': [], 'targets': {'sodium_mg': {'max': 1500}}},
                          'stones': {'label': 'Kidney stones', 'modules': ['stones'],
                                     'targets': {'vitamin_c_mg': {'max': 1000}, 'fluid_oz': {'min': 100, 'max': 120}}}}},
    'untracked': ['omega3_mg'],
    'trackable': ['protein_g', 'calcium_mg', 'sodium_mg', 'oxalate_mg', 'omega3_mg', 'vitamin_c_mg', 'fiber_g', 'fluid_oz'],
    'reference': '# notes',
    'knowledge': '# general',
}
LAYERED['items'] = [dict(KNOWLEDGE['items'][0], notes='for me: 2 pieces a day'), KNOWLEDGE['items'][1]]
LAYERED['modules']['stones']['notes'] = '# stones'


class PresetTest(Base):
    def setUp(self):
        super().setUp()
        self.s3.objects[lf.KNOWLEDGE_FILE] = json.dumps(LAYERED).encode()

    def settings(self, user, **body):
        r = self.post(user, {'action': 'save_settings', **body})
        return r['statusCode'], json.loads(r['body'])

    def test_no_preset_is_the_general_numbers(self):
        _, v = self.get(SAM)
        self.assertIsNone(v['preset'])
        self.assertEqual(v['targets']['fiber_g']['min'], 30)
        self.assertEqual(v['modules'], {'stones': False, 'muscle': False})
        self.assertNotIn('omega3_mg', v['tracked'])       # off until turned on
        self.assertNotIn('omega3_mg', v['targets'])
        self.assertNotIn('oxalate_mg', v['tracked'])      # comes with the stones module
        self.assertNotIn('ca_ox_ratio', v['targets'])
        self.assertEqual(set(v['choices']['goals']), {'muscle', 'low_sodium', 'stones'})

    def test_layers_base_modules_goals(self):
        code, v = self.settings(SAM, preset={'base': 'man', 'goals': ['stones', 'muscle']})
        self.assertEqual(code, 200)
        self.assertEqual(v['preset'], {'base': 'man', 'goals': ['muscle', 'stones']})   # the file's order
        t = v['targets']
        self.assertEqual(t['fiber_g']['min'], 38)                                         # base
        self.assertEqual((t['protein_g']['min_per_lb'], t['protein_g']['notes']), (0.65, 'grow'))   # goal
        self.assertEqual(t['vitamin_c_mg'], {'min': 80, 'max': 1000, 'notes': 'c'})       # goal changes only the max
        self.assertEqual((t['fluid_oz']['min'], t['fluid_oz']['max']), (100, 120))
        self.assertEqual(t['oxalate_mg']['covered_ca_ox'], 4)                             # module on with its goal
        self.assertIn('ca_ox_ratio', t)
        self.assertEqual(v['modules'], {'stones': True, 'muscle': True})

    def test_abs_bounds_replace_per_lb(self):
        k = dict(LAYERED, presets={'bases': {}, 'goals': {'flat': {'label': 'F', 'targets': {'protein_g': {'min': 100}}}}})
        self.s3.objects[lf.KNOWLEDGE_FILE] = json.dumps(k).encode()
        _, v = self.settings(SAM, preset={'base': None, 'goals': ['flat']})
        self.assertEqual(v['targets']['protein_g'], {'min': 100, 'notes': 'general'})

    def test_own_targets_on_top_and_reset_to_preset(self):
        self.settings(SAM, preset={'base': 'woman', 'goals': ['low_sodium']})
        code, v = self.settings(SAM, targets={'fiber_g': {'min': 30}, 'sodium_mg': {}, 'protein_g': {'min_per_lb': 0.6, 'max_per_lb': None}},
                                modules={'stones': True}, tracking={'omega3_mg': True})
        self.assertEqual(code, 200)
        self.assertEqual(v['targets']['fiber_g'], {'min': 30, 'notes': 'f'})
        self.assertEqual(v['preset_targets']['fiber_g']['min'], 25)                     # what reset would give
        self.assertEqual(v['targets']['sodium_mg'], {'notes': 's'})                     # {} = no target
        self.assertEqual(v['targets']['protein_g'], {'min_per_lb': 0.6, 'notes': 'general'})
        self.assertTrue(v['modules']['stones'])
        self.assertIn('omega3_mg', v['tracked'])
        _, v = self.settings(SAM, targets={'fiber_g': None})                             # one back to the preset
        self.assertEqual(v['targets']['fiber_g']['min'], 25)
        _, v = self.settings(SAM, reset='preset')
        self.assertEqual(v['own'], {'targets': {}, 'modules': {}, 'tracking': {}})
        self.assertEqual(v['targets']['sodium_mg']['max'], 1500)
        self.assertFalse(v['modules']['stones'])
        self.assertNotIn('omega3_mg', v['tracked'])
        self.assertEqual(v['preset'], {'base': 'woman', 'goals': ['low_sodium']})      # the preset itself stays

    def test_module_off_by_hand_beats_its_goal(self):
        self.settings(SAM, preset={'base': None, 'goals': ['stones']}, modules={'stones': False})
        _, v = self.get(SAM)
        self.assertFalse(v['modules']['stones'])
        self.assertNotIn('oxalate_mg', v['targets'])
        self.assertNotIn('oxalate_mg', v['tracked'])
        self.assertEqual(v['targets']['vitamin_c_mg']['max'], 1000)                    # the goal's own targets still apply

    def test_untracked_nutrient_has_no_target(self):
        _, v = self.settings(SAM, tracking={'sodium_mg': False})
        self.assertNotIn('sodium_mg', v['tracked'])
        self.assertNotIn('sodium_mg', v['targets'])
        _, v = self.settings(SAM, tracking={'oxalate_mg': True})                        # can't track it without the module
        self.assertNotIn('oxalate_mg', v['tracked'])

    def test_clearing_the_preset(self):
        self.settings(SAM, preset={'base': 'man', 'goals': []})
        _, v = self.settings(SAM, preset=None)
        self.assertIsNone(v['preset'])
        self.assertEqual(v['targets']['fiber_g']['min'], 30)

    def test_bad_settings_are_refused_and_nothing_saved(self):
        bad = [{'preset': {'base': 'child'}}, {'preset': {'goals': ['fly']}}, {'preset': 'man'},
               {'targets': {'made_up': {'min': 1}}}, {'targets': {'fiber_g': {'min': -1}}}, {'targets': {'fiber_g': {'min': 5, 'max': 2}}},
               {'targets': {'protein_g': {'min': 90, 'min_per_lb': 0.6}}}, {'targets': {'fiber_g': {'low': 3}}}, {'targets': {'fiber_g': 'lots'}},
               {'modules': {'wings': True}}, {'modules': {'stones': 'yes'}}, {'tracking': {'fiber_g': 1}}, {'reset': 'everything'},
               {'ui': {'weight_unit': 'stone'}}, {'ui': {'fluid_unit': 'cups'}}, {'ui': {'wake': '7am'}}, {'ui': {'sleep': '24:00'}},
               {'ui': {'wake': '07:00', 'sleep': '07:00'}}, {'ui': {'sitting_min': 5}}, {'ui': {'sitting_min': 45.5}}, {'ui': {'sitting_min': True}}, {}]
        for body in bad:
            code, _ = self.settings(SAM, **body)
            self.assertEqual(code, 400, body)
        self.assertEqual(self.s3.puts, [])

    def test_page_settings_units_hours_and_meal_window(self):
        code, v = self.settings(SAM, ui={'weight_unit': 'kg', 'fluid_unit': 'ml', 'wake': '06:30', 'sleep': '22:00', 'sitting_min': 30})
        self.assertEqual(code, 200)
        self.assertEqual(v['ui'], {'weight_unit': 'kg', 'fluid_unit': 'ml', 'wake': '06:30', 'sleep': '22:00', 'sitting_min': 30})
        self.assertEqual(self.settings(SAM, ui={'sleep': '06:30'})[0], 400)            # same as the saved wake time

    def notes(self, user):
        r = lf.handle_nutrition({'httpMethod': 'GET', 'queryStringParameters': {'notes': '1'}}, {}, user)
        return r['statusCode'], json.loads(r['body'])

    def test_notes_follow_modules_and_role(self):
        code, n = self.notes(SAM)
        self.assertEqual((code, n), (200, {'knowledge': '# general', 'modules': []}))
        self.settings(SAM, preset={'base': None, 'goals': ['stones']})
        _, n = self.notes(SAM)
        self.assertEqual(n['modules'], [{'name': 'stones', 'label': 'Kidney stones', 'notes': '# stones'}])
        self.assertNotIn('reference', n)
        self.assertEqual(self.notes(OWNER)[1]['reference'], '# notes')

    def test_food_notes_are_the_owners_only(self):
        self.assertNotIn('notes', self.get(SAM)[1]['items'][0])
        self.assertEqual(self.get(OWNER)[1]['items'][0]['notes'], 'for me: 2 pieces a day')

    def test_phase_no_longer_saved(self):
        self.post(SAM, {'action': 'save_profile', 'weight_lb': 150, 'phase': 'growth'})
        self.assertEqual(self.get(SAM)[1]['profile'], {'weight_lb': 150})


class MigrationTest(Base):
    def setUp(self):
        super().setUp()
        self.s3.objects[lf.KNOWLEDGE_FILE] = json.dumps(LAYERED).encode()

    def put(self, user, doc):
        self.s3.objects[lf.user_doc_key(user)] = json.dumps(doc).encode()

    def test_owner_v3_file_keeps_stones_on(self):
        self.put(OWNER, {'version': 3, 'days': {}, 'profile': {'weight_lb': 150, 'phase': 'growth'},
                         'settings': {'targets': {}, 'modules': {'stones': True}, 'ui': {'chart': ['protein_g']}}})
        _, v = self.get(OWNER)
        self.assertTrue(v['modules']['stones'])
        self.assertIn('oxalate_mg', v['targets'])
        self.assertEqual(v['own']['modules'], {'stones': True})
        self.assertEqual(v['ui'], {'chart': ['protein_g']})
        self.post(OWNER, {'action': 'save_settings', 'preset': {'base': 'man', 'goals': ['stones']}})
        _, v = self.get(OWNER)
        self.assertEqual(v['own']['modules'], {})    # the goal gives it now, so it's no longer a choice of your own
        self.assertTrue(v['modules']['stones'])

    def test_member_v3_default_off_is_dropped(self):
        self.put(SAM, {'version': 3, 'days': {}, 'profile': {}, 'settings': {'targets': {}, 'modules': {'stones': False}, 'ui': {}}})
        self.post(SAM, {'action': 'save_settings', 'preset': {'base': None, 'goals': ['stones']}})
        _, v = self.get(SAM)
        self.assertTrue(v['modules']['stones'])      # the old "off" was only a default, so the goal turns it on
        self.assertEqual(self.s3.doc(lf.user_doc_key(SAM))['version'], lf.DOC_VERSION)

    def test_old_knowledge_file_still_works(self):
        old = {'items': KNOWLEDGE['items'], 'reference': '',
               'targets': {'protein_g': {'maintain': {'min_per_lb': 0.55}, 'growth': {'min_per_lb': 0.65}, 'notes': 'p'},
                           'oxalate_mg': {'max': 50}, 'fiber_g': {'min': 30}}}
        self.s3.objects[lf.KNOWLEDGE_FILE] = json.dumps(old).encode()
        self.put(OWNER, {'version': 3, 'days': {}, 'profile': {}, 'settings': {'modules': {'stones': True}}})
        _, v = self.get(OWNER)
        self.assertEqual(v['targets']['protein_g'], {'notes': 'p', 'min_per_lb': 0.55})
        self.assertEqual(v['targets']['oxalate_mg']['max'], 50)
        _, v = self.get(SAM)
        self.assertNotIn('oxalate_mg', v['targets'])


if __name__ == '__main__':
    unittest.main()
