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
        self.assertEqual(set(data), {'version', 'days', 'profile', 'settings', 'foods', 'metadata'})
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

    def test_first_run_setup_is_remembered(self):
        # #194: a new person has no "onboarded" yet; finishing or skipping saves it
        self.assertNotIn('onboarded', self.get(SAM)[1]['ui'])
        self.assertEqual(self.post(SAM, {'action': 'save_settings', 'ui': {'onboarded': True}})['statusCode'], 200)
        self.assertIs(self.get(SAM)[1]['ui']['onboarded'], True)
        self.assertEqual(self.post(SAM, {'action': 'save_settings', 'ui': {'onboarded': 1}})['statusCode'], 400)

    def test_bad_settings_are_refused(self):
        for ui in ({'chart': []}, {'chart': ['x'] * 9}, {'chart': ['Bad Key']}, {'past_meals': 'yes'}, {'onboarded': 'yes'}, {}):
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

    def test_nutrient_order_is_saved_next_to_the_chart(self):
        self.settings(SAM, ui={'chart': ['protein_g']})
        code, v = self.settings(SAM, ui={'order': ['sodium_mg', 'protein_g', 'sodium_mg', 'new_one_g']})
        self.assertEqual(code, 200)
        self.assertEqual(v['ui'], {'chart': ['protein_g'], 'order': ['sodium_mg', 'protein_g', 'new_one_g']})   # duplicates dropped
        for bad in ('protein_g', [1], ['Bad Key'], ['k'] * 41):
            self.assertEqual(self.settings(SAM, ui={'order': bad})[0], 400)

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


class FoodsBase(Base):
    APPLE = {'name': 'Apples, raw, with skin', 'unit': 'medium', 'default_servings': 1, 'section': 'Fruits',
             'serving': '1 medium = 182 g', 'nutrients': {'calcium_mg': 11, 'fiber_g': 4.4}, 'unknown': ['oxalate_mg']}

    def setUp(self):
        super().setUp()
        k = dict(KNOWLEDGE, items=KNOWLEDGE['items'] + [{'id': 'old', 'name': 'Old', 'unit': 'x', 'nutrients': {}, 'archived': True}])
        self.s3.objects[lf.KNOWLEDGE_FILE] = json.dumps(k).encode()

    def put(self, user, doc):
        self.s3.objects[lf.user_doc_key(user)] = json.dumps(doc).encode()

    def ok(self, user, body):
        r = self.post(user, body)
        self.assertEqual(r['statusCode'], 200, r['body'])
        return json.loads(r['body'])

    def bad(self, user, body):
        puts = len(self.s3.puts)
        r = self.post(user, body)
        self.assertEqual(r['statusCode'], 400, r['body'])
        self.assertEqual(len(self.s3.puts), puts)   # nothing saved
        return json.loads(r['body'])['error']

    def saved_foods(self, user):
        return self.s3.doc(lf.user_doc_key(user))['foods']


class FoodsTest(FoodsBase):
    """Favorites and each person's own foods (#191)."""
    # -- favorites
    def test_file_from_before_favorites_lists_every_shared_food(self):
        self.put(OWNER, {'version': 4, 'days': {}, 'profile': {}, 'settings': {}})
        _, v = self.get(OWNER)
        self.assertEqual(v['favorites'], ['tofu', 'milk'])     # archived ones aren't listed
        self.assertNotIn('own', v['items'][0])

    def test_foods_in_a_group_wait_to_be_starred(self):
        dish = {'id': 'adobo', 'name': 'Adobo', 'unit': 'serving', 'group': 'Filipino foods', 'tags': 'chicken', 'nutrients': {'protein_g': 30}}
        self.s3.objects[lf.KNOWLEDGE_FILE] = json.dumps(dict(KNOWLEDGE, items=[*KNOWLEDGE['items'], dish])).encode()
        before = self.get(OWNER)[1]
        self.assertNotIn('adobo', before['favorites'])
        self.assertIn('adobo', [i['id'] for i in before['items']])
        self.post(OWNER, {'action': 'favorite', 'item_id': 'adobo', 'on': True})
        self.assertEqual(self.get(OWNER)[1]['favorites'], [*before['favorites'], 'adobo'])
        # a save's reply leaves the group's foods out only when the page asks
        full = json.loads(self.log(OWNER)['body'])
        self.assertIn('adobo', [i['id'] for i in full['items']])
        self.assertNotIn('brief', full)
        r = json.loads(self.post(OWNER, {'action': 'log', 'date': '2026-12-10', 'item_id': 'adobo', 'servings': 1, 'at': None, 'brief': True})['body'])
        self.assertTrue(r['brief'])
        self.assertEqual([i['id'] for i in r['items']], [i['id'] for i in full['items'] if i['id'] != 'adobo'])
        self.assertIn('adobo', r['favorites'])
        self.assertEqual(r['days']['2026-12-10']['entries']['adobo']['servings'], 1)

    def test_a_burst_on_several_foods_is_one_save(self):
        def change(item, servings):
            return {'action': 'log', 'date': '2026-12-10', 'item_id': item, 'servings': servings, 'at': None}
        self.assertEqual(self.get(SAM)[1]['log_many'], lf.MAX_LOG_MANY)
        self.s3.puts.clear()
        v = self.ok(SAM, {'action': 'log_many', 'changes': [change('tofu', 2), change('milk', 1)]})
        self.assertEqual({k: e['servings'] for k, e in v['days']['2026-12-10']['entries'].items()}, {'tofu': 2, 'milk': 1})
        self.assertEqual(len(self.s3.puts), 1)
        self.assertNotIn('refused', v)
        # One that can't be saved is reported; the rest still are.
        v = self.ok(SAM, {'action': 'log_many', 'changes': [change('gone', 1), change('milk', 0), change('tofu', 3)]})
        self.assertEqual([r['item_id'] for r in v['refused']], ['gone'])
        self.assertEqual({k: e['servings'] for k, e in v['days']['2026-12-10']['entries'].items()}, {'tofu': 3})
        for bad in ([], 'x', ['x'], [change('gone', 1)], [change('tofu', 1)] * (lf.MAX_LOG_MANY + 1)):
            self.assertEqual(self.post(SAM, {'action': 'log_many', 'changes': bad})['statusCode'], 400)

    def test_new_person_starts_with_no_favorites(self):
        _, v = self.get(SAM)
        self.assertEqual(v['favorites'], [])
        self.assertEqual([i['id'] for i in v['items']], ['tofu', 'milk', 'old'])   # still searchable

    def test_first_change_saves_the_whole_list(self):
        self.put(OWNER, {'version': 4, 'days': {}, 'profile': {}, 'settings': {}})
        v = self.ok(OWNER, {'action': 'favorite', 'item_id': 'tofu', 'on': False})
        self.assertEqual(v['favorites'], ['milk'])
        self.assertEqual(self.saved_foods(OWNER)['favorites'], ['milk'])
        v = self.ok(OWNER, {'action': 'favorite', 'item_id': 'tofu', 'on': True})
        self.assertEqual(v['favorites'], ['milk', 'tofu'])    # added at the end
        v = self.ok(OWNER, {'action': 'favorite', 'item_id': 'tofu', 'on': True})
        self.assertEqual(v['favorites'], ['milk', 'tofu'])    # no duplicates

    def test_favorite_needs_a_real_food(self):
        self.bad(SAM, {'action': 'favorite', 'item_id': 'nope', 'on': True})
        self.bad(SAM, {'action': 'favorite', 'item_id': 'tofu', 'on': 'yes'})
        self.bad(SAM, {'action': 'favorite', 'item_id': 'fdc-171688', 'on': True})          # catalog food without its record
        self.bad(SAM, {'action': 'favorite', 'item_id': 'fdc-1x', 'on': True, 'food': self.APPLE})

    def test_catalog_food_is_copied_in_when_favorited(self):
        v = self.ok(SAM, {'action': 'favorite', 'item_id': 'fdc-171688', 'on': True, 'food': dict(self.APPLE, source='fdc:999')})
        self.assertEqual(v['favorites'], ['fdc-171688'])
        apple = next(i for i in v['items'] if i['id'] == 'fdc-171688')
        self.assertTrue(apple['own'])
        self.assertEqual(apple['source'], 'fdc:171688')        # from the id, not from the page
        self.assertEqual(apple['unknown'], ['oxalate_mg'])
        self.assertEqual(apple['nutrients'], {'calcium_mg': 11, 'fiber_g': 4.4})
        v = self.ok(SAM, {'action': 'favorite', 'item_id': 'fdc-171688', 'on': False})
        self.assertEqual(v['favorites'], [])
        self.assertIn('fdc-171688', self.saved_foods(SAM)['custom'])   # still yours (its edits stay)

    # -- logging
    def test_logging_a_catalog_food_copies_it_without_favoriting(self):
        v = self.ok(SAM, {'action': 'log', 'date': '2026-12-10', 'item_id': 'fdc-171688', 'servings': 1, 'food': self.APPLE})
        e = v['days']['2026-12-10']['entries']['fdc-171688']
        self.assertEqual((e['name'], e['unit'], e['per']), ('Apples, raw, with skin', 'medium', {'calcium_mg': 11, 'fiber_g': 4.4}))
        self.assertEqual(v['favorites'], [])
        v = self.ok(SAM, {'action': 'log', 'date': '2026-12-10', 'item_id': 'fdc-171688', 'servings': 2})   # now it's known
        self.assertEqual(v['days']['2026-12-10']['entries']['fdc-171688']['servings'], 2)

    def test_past_meal_with_own_and_catalog_foods(self):
        mine = self.ok(SAM, {'action': 'save_food', 'food': {'name': 'Dhal puri', 'unit': 'piece', 'nutrients': {'protein_g': 8}}})
        my_id = mine['favorites'][0]
        v = self.ok(SAM, {'action': 'log_meal', 'date': '2026-12-10', 'at': '2026-12-10T13:00:00Z',
                          'items': [{'item_id': my_id, 'servings': 2}, {'item_id': 'fdc-171688', 'servings': 1, 'food': self.APPLE}]})
        e = v['days']['2026-12-10']['entries']
        self.assertEqual(e[my_id]['per'], {'protein_g': 8})
        self.assertEqual(e['fdc-171688']['events'], [{'at': '2026-12-10T13:00:00Z', 'servings': 1}])

    def test_someone_elses_food_is_unknown(self):
        mine = self.ok(SAM, {'action': 'save_food', 'food': {'name': 'Secret snack', 'unit': 'bar'}})
        my_id = mine['favorites'][0]
        self.bad(OWNER, {'action': 'log', 'date': '2026-12-10', 'item_id': my_id, 'servings': 1})
        self.bad(OWNER, {'action': 'delete_food', 'item_id': my_id})
        self.assertNotIn(my_id, [i['id'] for i in self.get(OWNER)[1]['items']])

    # -- own foods
    def test_new_food_goes_on_today_and_edits_keep_history(self):
        v = self.ok(SAM, {'action': 'save_food', 'food': {'name': 'Yellow-pea pasta!', 'unit': 'cup', 'default_servings': 1.5,
                                                          'section': 'Carbs', 'nutrients': {'protein_g': 12, 'fiber_g': 5}}})
        food_id = v['favorites'][0]
        self.assertRegex(food_id, r'^my-yellow-pea-pasta-[0-9a-f]{6}$')
        item = next(i for i in v['items'] if i['id'] == food_id)
        self.assertEqual((item['unit'], item['default_servings'], item['section'], item['kind']), ('cup', 1.5, 'Carbs', 'food'))
        self.ok(SAM, {'action': 'log', 'date': '2026-12-10', 'item_id': food_id, 'servings': 1.5})
        v = self.ok(SAM, {'action': 'save_food', 'food': {'id': food_id, 'name': 'Pea pasta', 'unit': 'cup', 'nutrients': {'protein_g': 14}}})
        item = next(i for i in v['items'] if i['id'] == food_id)
        self.assertEqual((item['name'], item['nutrients']), ('Pea pasta', {'protein_g': 14}))
        logged = v['days']['2026-12-10']['entries'][food_id]
        self.assertEqual((logged['name'], logged['per']), ('Yellow-pea pasta!', {'protein_g': 12, 'fiber_g': 5}))   # as logged
        self.assertEqual(v['favorites'], [food_id])           # an edit doesn't add it twice

    def test_delete_food_keeps_logged_days(self):
        v = self.ok(SAM, {'action': 'save_food', 'food': {'name': 'Popcorn', 'unit': 'cup', 'nutrients': {'fiber_g': 1}}})
        food_id = v['favorites'][0]
        self.ok(SAM, {'action': 'log', 'date': '2026-12-10', 'item_id': food_id, 'servings': 2})
        v = self.ok(SAM, {'action': 'delete_food', 'item_id': food_id})
        self.assertEqual(v['favorites'], [])
        self.assertNotIn(food_id, [i['id'] for i in v['items']])
        self.assertEqual(v['days']['2026-12-10']['entries'][food_id]['servings'], 2)
        self.bad(SAM, {'action': 'delete_food', 'item_id': food_id})

    def test_shared_foods_cant_be_edited_or_deleted(self):
        self.bad(SAM, {'action': 'save_food', 'food': {'id': 'tofu', 'name': 'Tofu'}})
        self.bad(SAM, {'action': 'save_food', 'food': {'id': 'my-not-there-000000', 'name': 'X'}})
        self.bad(SAM, {'action': 'delete_food', 'item_id': 'tofu'})

    def test_bad_foods_are_refused(self):
        for food in (None, 'Tofu', {}, {'name': ' '}, {'name': 'x' * 81}, {'name': 'X', 'unit': 'u' * 31},
                     {'name': 'X', 'default_servings': 0}, {'name': 'X', 'default_servings': 51},
                     {'name': 'X', 'nutrients': {'vitamin_z': 1}}, {'name': 'X', 'nutrients': {'protein_g': -1}},
                     {'name': 'X', 'nutrients': {'protein_g': '5'}}, {'name': 'X', 'nutrients': []},
                     {'name': 'X', 'nutrients': {'sugar_g': 1, 'added_sugar_g': 2}},
                     {'name': 'X', 'nutrients': {'oxalate_mg': 10, 'oxalate_max_mg': 5}},
                     {'name': 'X', 'unknown': ['nope']}, {'name': 'X', 'color': 'red'}):
            self.bad(SAM, {'action': 'save_food', 'food': food})

    def test_a_value_makes_an_unknown_nutrient_known(self):
        self.ok(SAM, {'action': 'favorite', 'item_id': 'fdc-171688', 'on': True, 'food': self.APPLE})
        v = self.ok(SAM, {'action': 'save_food', 'food': dict(self.APPLE, id='fdc-171688', nutrients={'oxalate_mg': 1})})
        apple = next(i for i in v['items'] if i['id'] == 'fdc-171688')
        self.assertNotIn('unknown', apple)
        self.assertEqual(apple['source'], 'fdc:171688')        # kept through edits

    def test_caps(self):
        with mock.patch.object(lf, 'MAX_OWN_FOODS', 2), mock.patch.object(lf, 'MAX_FAVORITES', 3):
            self.ok(SAM, {'action': 'save_food', 'food': {'name': 'A'}})
            self.ok(SAM, {'action': 'save_food', 'food': {'name': 'B'}})
            self.assertIn('At most 2', self.bad(SAM, {'action': 'save_food', 'food': {'name': 'C'}}))
            self.ok(SAM, {'action': 'favorite', 'item_id': 'tofu', 'on': True})
            self.assertIn('At most 3', self.bad(SAM, {'action': 'favorite', 'item_id': 'milk', 'on': True}))

    def test_malformed_foods_in_a_file_are_dropped(self):
        self.put(SAM, {'version': 5, 'days': {}, 'profile': {}, 'settings': {},
                       'foods': {'favorites': ['tofu', 7, 'tofu', 'gone'], 'custom': {'my-ok-1': {'name': 'Ok'}, 'bad id': {'name': 'X'}, 'my-x-2': 'nope'}}})
        _, v = self.get(SAM)
        self.assertEqual(v['favorites'], ['tofu'])
        self.assertEqual([i['id'] for i in v['items'] if i.get('own')], ['my-ok-1'])

    def test_delete_all_data_clears_foods(self):
        self.ok(SAM, {'action': 'save_food', 'food': {'name': 'A'}})
        self.ok(SAM, {'action': 'delete_all_data', 'confirm': 'delete'})
        self.assertEqual(self.saved_foods(SAM), {'favorites': [], 'custom': {}})


    # -- fats: total fat and its kinds
    def test_fats_save_on_a_food_and_are_logged(self):
        fats = {'fat_g': 10, 'saturated_fat_g': 3, 'unsaturated_fat_g': 6.5, 'trans_fat_g': 0.5}
        v = self.ok(SAM, {'action': 'save_food', 'food': {'name': 'Trail mix', 'unit': 'handful', 'nutrients': fats}})
        food_id = v['favorites'][0]
        v = self.ok(SAM, {'action': 'log', 'date': '2026-12-10', 'item_id': food_id, 'servings': 2})
        self.assertEqual(v['days']['2026-12-10']['entries'][food_id]['per'], fats)
        for k in fats:
            self.assertIn(k, v['trackable'])

    def test_a_kind_of_fat_cant_be_more_than_the_total(self):
        self.assertIn('saturated', self.bad(SAM, {'action': 'save_food', 'food': {'name': 'X', 'nutrients': {'fat_g': 2, 'saturated_fat_g': 3.5}}}))
        self.bad(SAM, {'action': 'save_food', 'food': {'name': 'X', 'nutrients': {'fat_g': 0, 'trans_fat_g': 2}}})
        # labels round, so up to 1 g over is fine; with no total there's nothing to check
        self.ok(SAM, {'action': 'save_food', 'food': {'name': 'Y', 'nutrients': {'fat_g': 4.5, 'saturated_fat_g': 2, 'unsaturated_fat_g': 5}}})
        self.ok(SAM, {'action': 'save_food', 'food': {'name': 'Z', 'nutrients': {'saturated_fat_g': 3}}})

    def test_catalog_food_keeps_its_unknown_fats(self):
        food = dict(self.APPLE, nutrients={'fat_g': 5, 'saturated_fat_g': 1}, unknown=['oxalate_mg', 'unsaturated_fat_g', 'trans_fat_g'])
        v = self.ok(SAM, {'action': 'favorite', 'item_id': 'fdc-171688', 'on': True, 'food': food})
        item = next(i for i in v['items'] if i['id'] == 'fdc-171688')
        self.assertEqual(item['unknown'], ['oxalate_mg', 'unsaturated_fat_g', 'trans_fat_g'])

    def test_days_and_foods_from_before_fats_still_load(self):
        self.put(SAM, {'version': 5, 'days': {'2026-12-01': {'entries': {'tofu': {'servings': 2, 'per': {'protein_g': 11}, 'name': 'Tofu'}}, 'note': ''}},
                       'profile': {}, 'settings': {'tracking': {'fat_g': True}},
                       'foods': {'favorites': ['my-oats-1'], 'custom': {'my-oats-1': {'name': 'Oats', 'nutrients': {'fiber_g': 4}}}}})
        status, v = self.get(SAM)
        self.assertEqual(status, 200)
        self.assertEqual(v['days']['2026-12-01']['entries']['tofu']['per'], {'protein_g': 11})
        self.assertIn('fat_g', v['tracked'])
        self.ok(SAM, {'action': 'log', 'date': '2026-12-02', 'item_id': 'my-oats-1', 'servings': 1})


class RecipesTest(FoodsBase):
    """Own foods made of other foods (#208)."""
    def recipe(self, v, name='Smoothie'):
        return next(i for i in v['items'] if i['name'] == name)

    def smoothie(self, **over):
        return {'action': 'save_food', 'food': {'name': 'Smoothie', 'unit': 'glass', 'recipe': {
            'servings': 2, 'parts': [{'item_id': 'milk', 'amount': 1.5}, {'item_id': 'tofu', 'amount': 1}]}, **over}}

    def test_nutrients_are_the_sum_per_serving(self):
        v = self.ok(SAM, self.smoothie())
        item = self.recipe(v)
        self.assertEqual(item['nutrients'], {'calcium_mg': 225, 'fluid_oz': 6, 'protein_g': 5.5, 'oxalate_mg': 6.5})
        self.assertEqual(v['favorites'], [item['id']])                # on Today, like any new food
        self.assertNotIn('nutrients', self.saved_foods(SAM)['custom'][item['id']]['recipe'])
        v = self.ok(SAM, {'action': 'log', 'date': '2026-12-10', 'item_id': item['id'], 'servings': 2})
        self.assertEqual(v['days']['2026-12-10']['entries'][item['id']]['per'], item['nutrients'])

    def test_editing_a_part_changes_the_recipe_but_not_logged_days(self):
        pea = self.ok(SAM, {'action': 'save_food', 'food': {'name': 'Pea milk', 'unit': 'cup', 'nutrients': {'protein_g': 8}}})['favorites'][0]
        rid = self.recipe(self.ok(SAM, self.smoothie(recipe={'servings': 1, 'parts': [{'item_id': pea, 'amount': 2}]})))['id']
        self.ok(SAM, {'action': 'log', 'date': '2026-12-10', 'item_id': rid, 'servings': 1})
        v = self.ok(SAM, {'action': 'save_food', 'food': {'id': pea, 'name': 'Pea milk 2', 'unit': 'cup', 'nutrients': {'protein_g': 10}}})
        self.assertEqual(self.recipe(v)['nutrients'], {'protein_g': 20})
        self.assertEqual(self.recipe(v)['recipe']['parts'][0]['name'], 'Pea milk 2')
        self.assertEqual(v['days']['2026-12-10']['entries'][rid]['per'], {'protein_g': 16})
        # Deleted: the recipe keeps it as it last was, and can still be edited.
        v = self.ok(SAM, {'action': 'delete_food', 'item_id': pea})
        self.assertEqual(self.recipe(v)['nutrients'], {'protein_g': 20})
        self.assertTrue(self.recipe(v)['recipe']['parts'][0]['gone'])
        v = self.ok(SAM, self.smoothie(id=rid, recipe={'servings': 2, 'parts': [{'item_id': pea, 'amount': 2}, {'item_id': 'milk', 'amount': 1}]}))
        self.assertEqual(self.recipe(v)['nutrients'], {'protein_g': 10, 'calcium_mg': 150, 'fluid_oz': 4})
        self.assertEqual(self.recipe(v)['id'], rid)

    def test_usda_parts_are_not_added_to_your_foods(self):
        part = {'item_id': 'fdc-171688', 'amount': 2}
        self.bad(SAM, self.smoothie(recipe={'servings': 1, 'parts': [part]}))          # not known without its record
        v = self.ok(SAM, self.smoothie(recipe={'servings': 1, 'parts': [{**part, 'food': self.APPLE}]}))
        item = self.recipe(v)
        self.assertEqual([i['id'] for i in v['items'] if i.get('own')], [item['id']])
        self.assertEqual(item['nutrients'], {'calcium_mg': 22, 'fiber_g': 8.8})
        self.assertIn('oxalate_mg', item['unknown'])
        v = self.ok(SAM, self.smoothie(id=item['id'], recipe={'servings': 2, 'parts': [part]}))   # an edit needn't resend it
        self.assertEqual(self.recipe(v)['nutrients'], {'calcium_mg': 11, 'fiber_g': 4.4})

    def test_a_gap_in_one_part_is_a_gap_in_the_recipe(self):
        oil = self.ok(SAM, {'action': 'save_food', 'food': {'name': 'Oil', 'unit': 'tbsp', 'nutrients': {'fat_g': 14, 'saturated_fat_g': 2, 'unsaturated_fat_g': 12, 'trans_fat_g': 0}}})['favorites'][0]
        item = self.recipe(self.ok(SAM, self.smoothie(recipe={'servings': 1, 'parts': [{'item_id': oil, 'amount': 1}]})))
        self.assertNotIn('unknown', item)
        item = self.recipe(self.ok(SAM, self.smoothie(id=item['id'], recipe={'servings': 1, 'parts': [{'item_id': oil, 'amount': 1}, {'item_id': 'tofu', 'amount': 1}]})))
        self.assertEqual(item['nutrients']['fat_g'], 14)
        self.assertEqual(item['unknown'], list(lf.FAT_KEYS))          # tofu here has no fat numbers

    def test_worst_case_oxalate_adds_up_across_parts(self):
        nuts = self.ok(SAM, {'action': 'save_food', 'food': {'name': 'Nuts', 'unit': 'oz', 'nutrients': {'oxalate_mg': 20, 'oxalate_max_mg': 50}}})['favorites'][0]
        item = self.recipe(self.ok(SAM, self.smoothie(recipe={'servings': 1, 'parts': [{'item_id': nuts, 'amount': 1}, {'item_id': 'tofu', 'amount': 1}]})))
        self.assertEqual((item['nutrients']['oxalate_mg'], item['nutrients']['oxalate_max_mg']), (33, 63))

    def test_brief_reply_still_adds_up_foods_in_groups(self):
        k = dict(KNOWLEDGE, items=KNOWLEDGE['items'] + [{'id': 'rice', 'name': 'Rice', 'unit': 'cup', 'group': 'Everyday', 'nutrients': {'fiber_g': 3}}])
        self.s3.objects[lf.KNOWLEDGE_FILE] = json.dumps(k).encode()
        v = self.ok(SAM, {**self.smoothie(recipe={'servings': 1, 'parts': [{'item_id': 'rice', 'amount': 2}]}), 'brief': True})
        self.assertNotIn('rice', [i['id'] for i in v['items']])
        self.assertEqual(self.recipe(v)['nutrients'], {'fiber_g': 6})
        self.assertNotIn('gone', self.recipe(v)['recipe']['parts'][0])

    def test_bad_recipes_are_refused(self):
        rid = self.recipe(self.ok(SAM, self.smoothie()))['id']
        plain = self.ok(SAM, {'action': 'save_food', 'food': {'name': 'Plain'}})['favorites'][-1]
        milk = {'item_id': 'milk', 'amount': 1}
        for recipe in (None, [], {}, {'servings': 0, 'parts': [milk]}, {'servings': 1, 'parts': []}, {'servings': 1, 'parts': [milk, milk]},
                       {'servings': 1, 'parts': [{'item_id': 'milk', 'amount': 0}]}, {'servings': 1, 'parts': [{'item_id': 'nope', 'amount': 1}]},
                       {'servings': 1, 'parts': ['milk']}, {'servings': 1, 'parts': [{'item_id': rid, 'amount': 1}]},
                       {'servings': 1, 'parts': [milk] * 31}, {'servings': 1, 'parts': [milk], 'x': 1}):
            self.bad(SAM, self.smoothie(recipe=recipe))
        self.bad(SAM, self.smoothie(nutrients={'protein_g': 99}))
        self.bad(SAM, self.smoothie(id=plain))                                         # a food stays a food
        self.assertIn('reload', self.bad(SAM, {'action': 'save_food', 'food': {'id': rid, 'name': 'Smoothie', 'nutrients': {}}}))

    def test_malformed_recipe_in_a_file_is_dropped(self):
        self.put(SAM, {'version': 5, 'foods': {'favorites': [], 'custom': {
            'my-a-1': {'name': 'A', 'recipe': {'servings': 0, 'parts': []}}, 'my-b-2': {'name': 'B', 'recipe': 'x'}, 'my-c-3': {'name': 'C'}}}})
        _, v = self.get(SAM)
        self.assertEqual([i['id'] for i in v['items'] if i.get('own')], ['my-c-3'])


if __name__ == '__main__':
    unittest.main()
