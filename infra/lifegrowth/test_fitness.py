"""Fitness: sets, steps, moving up and storage: python3 -m unittest discover -p 'test_*.py' (in infra/lifegrowth)"""
import json
import unittest
from unittest import mock

from test_nutrition_storage import OWNER, SAM, FakeS3, lf


class FitnessTest(unittest.TestCase):
    def setUp(self):
        self.s3 = FakeS3()
        p = mock.patch.object(lf, 's3', self.s3)
        p.start()
        self.addCleanup(p.stop)

    def call(self, method='GET', body=None, user=OWNER, query=None):
        res = lf.handle_fitness({'httpMethod': method, 'body': json.dumps(body) if body is not None else None,
                                 'queryStringParameters': query}, {}, user)
        return res['statusCode'], json.loads(res['body'])

    def post(self, body, user=OWNER):
        status, doc = self.call('POST', body, user)
        self.assertEqual(status, 200, doc)
        return doc

    def refused(self, body):
        status, doc = self.call('POST', body)
        self.assertEqual(status, 400, doc)
        return doc['error']

    def activity(self, doc, aid):
        return next(a for a in doc['activities'] if a['id'] == aid)

    def test_starts_with_activities_and_saves_nothing_until_used(self):
        doc = self.call()[1]
        self.assertEqual([a['id'] for a in doc['activities']], ['pushup', 'squat', 'gripper', 'shadowboxing', 'swimming'])
        self.assertEqual((doc['sets'], self.s3.puts), ([], []))

    def test_each_unit_logs_its_own_amounts(self):
        self.post({'action': 'log', 'activity': 'pushup', 'n': 12, 'secs': 30})
        self.post({'action': 'log', 'activity': 'shadowboxing', 'n': 180})
        doc = self.post({'action': 'log', 'activity': 'swimming', 'n': 100, 'secs': 2280})
        push, box, swim = doc['sets']
        self.assertEqual((push['n'], push['step'], push['step_name']), (12, 'pushup-1', 'Wall'))
        self.assertNotIn('secs', push)
        self.assertEqual(box['n'], 180)
        self.assertEqual(box['step_name'], '4 × 3:00, 60 sec rest')
        self.assertEqual((swim['n'], swim['secs']), (100, 2280))

    def test_bad_sets_are_refused(self):
        for body in ({'activity': 'nope', 'n': 1}, {'activity': 'pushup'}, {'activity': 'pushup', 'n': -1},
                     {'activity': 'pushup', 'n': 1.5}, {'activity': 'pushup', 'n': True}, {'activity': 'pushup', 'n': 5, 'side': 'left'},
                     {'activity': 'gripper', 'n': 5}, {'activity': 'pushup', 'n': 5, 'at': '2999-01-01T00:00:00Z'},
                     {'activity': 'pushup', 'n': 5, 'at': 'soon'}, {'activity': ['pushup'], 'n': 5}):
            self.refused({'action': 'log', **body})
        self.assertEqual(self.s3.puts, [])

    def test_sets_stay_in_time_order_and_in_utc(self):
        self.post({'action': 'log', 'activity': 'pushup', 'n': 1, 'at': '2026-12-02T10:00:00Z'})
        doc = self.post({'action': 'log', 'activity': 'pushup', 'n': 2, 'at': '2026-12-01T20:00:00-05:00'})
        self.assertEqual([(s['n'], s['at']) for s in doc['sets']], [(2, '2026-12-02T01:00:00Z'), (1, '2026-12-02T10:00:00Z')])

    def test_left_and_right_sit_on_different_steps(self):
        doc = self.post({'action': 'move_up', 'activity': 'gripper', 'side': 'right', 'from': 'gripper-1'})
        self.assertEqual(self.activity(doc, 'gripper')['at'], {'left': 'gripper-1', 'right': 'gripper-2'})
        self.post({'action': 'log', 'activity': 'gripper', 'side': 'left', 'n': 12})
        doc = self.post({'action': 'log', 'activity': 'gripper', 'side': 'right', 'n': 3})
        self.assertEqual([s['step_name'] for s in doc['sets']], ['Guide, 60 lb', 'Sport, 80 lb'])

    def test_moving_up_keeps_history_and_settles_a_choice(self):
        self.post({'action': 'log', 'activity': 'pushup', 'n': 12})
        self.post({'action': 'move_up', 'activity': 'pushup', 'from': 'pushup-1'})
        self.post({'action': 'move_up', 'activity': 'pushup', 'from': 'pushup-2'})
        doc = self.post({'action': 'move_up', 'activity': 'pushup', 'from': 'pushup-3', 'to': 'Decline'})
        a = self.activity(doc, 'pushup')
        self.assertEqual((a['at'], a['steps'][3]['name']), ({'': 'pushup-4'}, 'Decline'))
        self.assertEqual((doc['sets'][0]['step'], doc['sets'][0]['step_name']), ('pushup-1', 'Wall'))

    def test_moving_past_the_last_step_adds_one(self):
        for i in range(1, 7):
            self.post({'action': 'move_up', 'activity': 'squat', 'from': f'squat-{i}'})
        self.assertIn('Name', self.refused({'action': 'move_up', 'activity': 'squat', 'from': 'squat-7'}))
        doc = self.post({'action': 'move_up', 'activity': 'squat', 'from': 'squat-7', 'to': 'Weighted pistol squat 20 lb'})
        a = self.activity(doc, 'squat')
        self.assertEqual((len(a['steps']), a['steps'][7]['name'], a['steps'][7]['sets'], a['at']['']),
                         (8, 'Weighted pistol squat 20 lb', 3, a['steps'][7]['id']))

    def test_a_repeated_tap_cannot_skip_a_step(self):
        body = {'action': 'move_up', 'activity': 'pushup', 'from': 'pushup-1'}
        self.post(body)
        self.refused(body)

    def test_staying_lasts_until_the_step_changes(self):
        doc = self.post({'action': 'stay', 'activity': 'pushup'})
        self.assertEqual(self.activity(doc, 'pushup')['stay'], {'': 'pushup-1'})
        doc = self.post({'action': 'move_up', 'activity': 'pushup', 'from': 'pushup-1'})
        self.assertEqual(self.activity(doc, 'pushup')['stay'], {})
        self.refused({'action': 'stay', 'activity': 'swimming'})

    def test_edit_and_delete_a_set(self):
        s = self.post({'action': 'log', 'activity': 'pushup', 'n': 12, 'note': 'slow'})['sets'][0]
        s = self.post({'action': 'edit_set', 'id': s['id'], 'n': 10, 'at': '2026-12-01T10:00:00Z'})['sets'][0]
        self.assertEqual((s['n'], s['at'], s.get('note'), s['step']), (10, '2026-12-01T10:00:00Z', None, 'pushup-1'))
        self.assertEqual(self.post({'action': 'delete_set', 'id': s['id']})['sets'], [])

    def test_editing_an_activity_keeps_step_ids_and_place(self):
        a = self.activity(self.post({'action': 'move_up', 'activity': 'pushup', 'from': 'pushup-1'}), 'pushup')
        a = {**a, 'paused': True, 'steps': [{'name': 'Wall', 'sets': 3, 'count': 15}] + a['steps']}
        got = self.activity(self.post({'action': 'save_activity', 'activity': a}), 'pushup')
        self.assertEqual((got['at'], got['paused'], len(got['steps'])), ({'': 'pushup-2'}, True, 7))
        # Removing the current step falls back to the first one.
        got = self.activity(self.post({'action': 'save_activity', 'activity': {**got, 'steps': got['steps'][:1]}}), 'pushup')
        self.assertEqual(got['at'], {'': got['steps'][0]['id']})

    def test_new_activity_without_steps(self):
        doc = self.post({'action': 'save_activity', 'activity': {'name': 'Plank', 'unit': 'time', 'areas': ['Core']}})
        a = doc['activities'][-1]
        self.assertEqual((a['name'], a['at'], a['goal'], a['sides']), ('Plank', {}, None, False))
        self.post({'action': 'log', 'activity': a['id'], 'n': 60})
        self.assertIn("can't change", self.refused({'action': 'save_activity', 'activity': {**a, 'unit': 'reps'}}))
        self.assertIn('Pause', self.refused({'action': 'delete_activity', 'id': a['id']}))
        for bad in ({'name': '', 'unit': 'reps'}, {'name': 'x', 'unit': 'miles'}, {'name': 'x', 'unit': 'reps', 'areas': ['Tail']},
                    {'name': 'x', 'unit': 'reps', 'steps': [{'name': 'a', 'sets': 0, 'count': 1}]}, None, []):
            self.refused({'action': 'save_activity', 'activity': bad})

    def test_files_are_separate_and_download_and_delete_work(self):
        self.post({'action': 'log', 'activity': 'pushup', 'n': 12})
        self.post({'action': 'log', 'activity': 'pushup', 'n': 5}, SAM)
        self.assertEqual(self.s3.puts, ['users/111/fitness.json', 'users/222/fitness.json'])
        self.assertNotIn('me', self.call(query={'export': '1'})[1])
        self.refused({'action': 'delete_all_data'})
        self.assertEqual(self.post({'action': 'delete_all_data', 'confirm': 'delete'})['sets'], [])
        self.assertEqual(len(self.call(user=SAM)[1]['sets']), 1)

    def test_a_set_at_a_harder_step_raises_the_level(self):
        doc = self.post({'action': 'log', 'activity': 'pushup', 'step': 'pushup-3', 'n': 2})
        self.assertEqual(self.activity(doc, 'pushup')['at'], {'': 'pushup-1'})      # not enough clean reps
        a = self.activity(self.call()[1], 'pushup')
        a['steps'][3]['name'] = 'Diamond / Decline'     # a choice
        self.post({'action': 'save_activity', 'activity': a})
        doc = self.post({'action': 'log', 'activity': 'pushup', 'step': 'pushup-4', 'as': 'Decline', 'n': 3})
        a = self.activity(doc, 'pushup')
        self.assertEqual((a['at'], a['steps'][3]['name']), ({'': 'pushup-4'}, 'Decline'))
        doc = self.post({'action': 'log', 'activity': 'pushup', 'step': 'pushup-1', 'n': 30})
        self.assertEqual((self.activity(doc, 'pushup')['at'], doc['sets'][-1]['step_name']), ({'': 'pushup-4'}, 'Wall'))   # a warm-up lowers nothing
        self.refused({'action': 'log', 'activity': 'pushup', 'step': 'pushup-2', 'as': 'Diamond', 'n': 3})

    def test_a_harder_round_does_not_raise_a_timed_activity(self):
        doc = self.post({'action': 'log', 'activity': 'shadowboxing', 'step': 'shadowboxing-5', 'n': 180})
        self.assertEqual((self.activity(doc, 'shadowboxing')['at'], doc['sets'][0]['step_name']), ({'': 'shadowboxing-1'}, '6 × 3:00, 30 sec rest'))
        doc = self.post({'action': 'baseline', 'activity': 'shadowboxing', 'strength': {'step': 'shadowboxing-3', 'n': 180}})
        self.assertEqual(self.activity(doc, 'shadowboxing')['at'], {'': 'shadowboxing-3'})

    def old_boxing(self, names):
        """A saved file from when shadowboxing's steps were drills."""
        doc = {k: v for k, v in self.call()[1].items() if k in ('version', 'activities', 'settings', 'metadata')}
        box = self.activity(doc, 'shadowboxing')
        box.update(steps=[{'id': f'shadowboxing-{i + 1}', 'name': n, 'sets': 4, 'count': 180} for i, n in enumerate(names)],
                   at={'': 'shadowboxing-2'}, stay={'': 'shadowboxing-2'})
        box.pop('note')
        doc['sets'] = [{'id': f'set_{i}', 'activity': 'shadowboxing', 'at': f'2026-12-30T10:0{i}:00Z', 'n': 180,
                        'step': f'shadowboxing-{i + 1}', 'step_name': names[i]} for i in range(4)]
        self.s3.put_object(Bucket='b', Key='users/111/fitness.json', Body=json.dumps(doc).encode())

    def test_old_shadowboxing_steps_become_rounds_and_rest(self):
        self.old_boxing(lf.OLD_BOX_STEPS)
        doc = self.call()[1]
        box = self.activity(doc, 'shadowboxing')
        self.assertEqual([(s['name'], s['sets']) for s in box['steps']], lf.BOX_STEPS)
        self.assertEqual((box['at'], box['stay'], box['note']), ({'': 'shadowboxing-1'}, {}, lf.BOX_NOTE))
        self.assertEqual({(s['step'], s['step_name']) for s in doc['sets']}, {('shadowboxing-1', '4 × 3:00, 60 sec rest')})
        self.assertEqual([s['drill'] for s in doc['sets']], lf.OLD_BOX_STEPS[:4])
        self.assertEqual(self.post({'action': 'move_up', 'activity': 'shadowboxing', 'from': 'shadowboxing-1'})['sets'], doc['sets'])
        self.assertEqual(self.activity(self.call()[1], 'shadowboxing')['at'], {'': 'shadowboxing-2'})     # only once

    def test_shadowboxing_steps_someone_changed_are_left_alone(self):
        names = ['My warm-up', *lf.OLD_BOX_STEPS[1:]]
        self.old_boxing(names)
        self.assertEqual([s['name'] for s in self.activity(self.call()[1], 'shadowboxing')['steps']], names)

    def test_an_activity_note_can_be_changed_and_removed(self):
        box = self.activity(self.call()[1], 'shadowboxing')
        for note, want in (('Hands up', 'Hands up'), (' ', None)):
            doc = self.post({'action': 'save_activity', 'activity': {**box, 'note': note}})
            self.assertEqual(self.activity(doc, 'shadowboxing').get('note'), want)
        self.refused({'action': 'save_activity', 'activity': {**box, 'note': 'x' * 501}})

    def test_only_that_side_is_raised_and_an_edit_can_raise_too(self):
        doc = self.post({'action': 'log', 'activity': 'gripper', 'side': 'right', 'step': 'gripper-2', 'n': 3})
        self.assertEqual(self.activity(doc, 'gripper')['at'], {'left': 'gripper-1', 'right': 'gripper-2'})
        s = self.post({'action': 'log', 'activity': 'gripper', 'side': 'left', 'n': 5})['sets'][-1]
        doc = self.post({'action': 'edit_set', 'id': s['id'], 'n': 5, 'step': 'gripper-3'})
        self.assertEqual(self.activity(doc, 'gripper')['at'], {'left': 'gripper-3', 'right': 'gripper-2'})

    def test_baseline_sets_the_level_and_only_lowers_it_when_confirmed(self):
        body = {'action': 'baseline', 'activity': 'squat', 'strength': {'step': 'squat-4', 'n': 4}, 'endurance': {'step': 'squat-2', 'n': 40}}
        doc = self.post(body)
        self.assertEqual(self.activity(doc, 'squat')['at'], {'': 'squat-4'})
        self.assertEqual([(s['baseline'], s['step'], s['n']) for s in doc['sets']], [('strength', 'squat-4', 4), ('endurance', 'squat-2', 40)])
        lower = {'action': 'baseline', 'activity': 'squat', 'strength': {'step': 'squat-3', 'n': 8}}
        self.assertIn('lower', self.refused(lower))
        self.assertEqual(len(self.call()[1]['sets']), 2)
        doc = self.post({**lower, 'lower': True})
        self.assertEqual(self.activity(doc, 'squat')['at'], {'': 'squat-3'})
        # A set from before that baseline can't undo it.
        doc = self.post({'action': 'log', 'activity': 'squat', 'step': 'squat-6', 'n': 5, 'at': '2026-12-01T10:00:00Z'})
        self.assertEqual(self.activity(doc, 'squat')['at'], {'': 'squat-3'})

    def test_bad_baselines_are_refused(self):
        for body in ({'activity': 'squat'}, {'activity': 'squat', 'strength': {'step': 'nope', 'n': 5}}, {'activity': 'squat', 'strength': []},
                     {'activity': 'squat', 'strength': {'step': 'squat-2', 'n': 2}}, {'activity': 'swimming', 'strength': {'step': 'squat-1', 'n': 5}},
                     {'activity': 'gripper', 'strength': {'step': 'gripper-1', 'n': 5}},
                     {'activity': 'squat', 'strength': {'step': 'squat-2', 'n': 5}, 'endurance': {'n': -1}}):
            self.refused({'action': 'baseline', **body})
        self.assertEqual(self.s3.puts, [])
        self.post({'action': 'baseline', 'activity': 'swimming', 'endurance': {'n': 40, 'secs': 900}})

    def test_own_next_step_goes_in_after_the_current_one(self):
        body = {'action': 'set_next', 'activity': 'pushup', 'from': 'pushup-1', 'name': 'Kitchen counter', 'sets': 2, 'count': 10}
        a = self.activity(self.post(body), 'pushup')
        self.assertEqual(([s['name'] for s in a['steps'][:3]], a['at']), (['Wall', 'Kitchen counter', 'Incline'], {'': 'pushup-1'}))
        self.assertEqual((a['steps'][1]['sets'], a['steps'][1]['count']), (2, 10))
        a = self.activity(self.post({**body, 'name': 'Stairs', 'up': True}), 'pushup')
        self.assertEqual(a['at'], {'': a['steps'][1]['id']})
        for bad in ({}, {'from': a['at'][''], 'name': ' '}, {'from': a['at'][''], 'sets': 0}):
            self.refused({**body, **bad})        # already moved on; no name; no sets

    def test_library_adds_with_one_save_and_is_never_stored(self):
        doc = self.call()[1]
        self.assertEqual(len({a['id'] for a in doc['library'] + doc['activities']}), len(doc['library']) + len(doc['activities']))
        for a in doc['library']:
            doc = self.post({'action': 'save_activity', 'activity': {**a, 'id': None}})
            got = doc['activities'][-1]
            self.assertEqual({**got, 'id': a['id'], 'areas': set(got['areas'])}, {**a, 'areas': set(a['areas'])})      # built-ins pass the editor's own checks unchanged
        self.assertNotIn('library', self.s3.doc('users/111/fitness.json'))
        self.assertNotIn('library', self.call(query={'export': '1'})[1])

    def test_body_weight_is_optional_and_can_be_forgotten(self):
        self.assertNotIn('body_lb', self.call()[1]['settings'])
        self.assertEqual(self.post({'action': 'settings', 'body_lb': 150})['settings'], {'group_min': 10, 'body_lb': 150})
        for bad in (0, 49, 1001, 'heavy', True):
            self.refused({'action': 'settings', 'body_lb': bad})
        self.assertEqual(self.post({'action': 'settings', 'body_lb': None})['settings'], {'group_min': 10})

    def test_loads_name_real_steps_and_a_step_can_have_its_own(self):
        doc = self.call()[1]
        names = {c for a in doc['activities'] + doc['library'] for s in a['steps'] for c in s['name'].split(' / ')}
        for family in doc['loads']:
            self.assertLessEqual(set(family) - {'weighted'}, names)
        # No step moves less than the one before it.
        for a in doc['activities'] + doc['library']:
            fam = next((f for f in doc['loads'] if any(c in f for s in a['steps'] for c in s['name'].split(' / '))), {})
            known = [v[0] if isinstance(v, list) else v['lb'] if isinstance(v, dict) else v for s in a['steps'] for v in [fam.get(s['name'].split(' / ')[0])] if v]
            self.assertEqual(known, sorted(known), a['name'])
        grip = next(a for a in doc['activities'] if a['id'] == 'gripper')     # measured, never the rating in the name
        self.assertTrue(all(any(s['name'] in f for f in doc['loads']) for s in grip['steps']))
        body = {'action': 'set_next', 'activity': 'pushup', 'from': 'pushup-1', 'name': 'Rings', 'sets': 3, 'count': 8}
        a = self.activity(self.post({**body, 'body': 60}), 'pushup')
        self.assertEqual((a['steps'][1]['body'], 'body' in a['steps'][0]), (60, False))
        a = self.activity(self.post({'action': 'save_activity', 'activity': a}), 'pushup')
        self.assertEqual(a['steps'][1]['body'], 60)      # an edit keeps it
        self.refused({**body, 'body': 0})
        self.assertNotIn('loads', self.s3.doc('users/111/fitness.json'))

    def test_group_window(self):
        self.assertEqual(self.post({'action': 'settings', 'group_min': 15})['settings']['group_min'], 15)
        self.refused({'action': 'settings', 'group_min': 0})
        doc = self.post({'action': 'settings', 'levels_hidden': True})
        self.assertEqual(doc['settings'], {'group_min': 15, 'levels_hidden': True})


if __name__ == '__main__':
    unittest.main()
