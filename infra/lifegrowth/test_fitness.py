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
        self.assertEqual((push['n'], push['step'], push['step_name']), (12, 'pushup-1', 'Incline'))
        self.assertNotIn('secs', push)
        self.assertEqual(box['n'], 180)
        self.assertNotIn('step', box)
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
        self.assertEqual([s['step_name'] for s in doc['sets']], ['Sport, 80 lb', 'Trainer, 100 lb'])

    def test_moving_up_keeps_history_and_settles_a_choice(self):
        self.post({'action': 'log', 'activity': 'pushup', 'n': 12})
        self.post({'action': 'move_up', 'activity': 'pushup', 'from': 'pushup-1'})
        doc = self.post({'action': 'move_up', 'activity': 'pushup', 'from': 'pushup-2', 'to': 'Weighted 10 lb'})
        a = self.activity(doc, 'pushup')
        self.assertEqual((a['at'], a['steps'][2]['name']), ({'': 'pushup-3'}, 'Weighted 10 lb'))
        self.assertEqual((doc['sets'][0]['step'], doc['sets'][0]['step_name']), ('pushup-1', 'Incline'))

    def test_moving_past_the_last_step_adds_one(self):
        for i in (1, 2):
            self.post({'action': 'move_up', 'activity': 'squat', 'from': f'squat-{i}'})
        self.assertIn('Name', self.refused({'action': 'move_up', 'activity': 'squat', 'from': 'squat-3'}))
        doc = self.post({'action': 'move_up', 'activity': 'squat', 'from': 'squat-3', 'to': 'Weighted 30 lb'})
        a = self.activity(doc, 'squat')
        self.assertEqual((len(a['steps']), a['steps'][3]['name'], a['steps'][3]['sets'], a['at']['']),
                         (4, 'Weighted 30 lb', 3, a['steps'][3]['id']))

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
        self.assertEqual((got['at'], got['paused'], len(got['steps'])), ({'': 'pushup-2'}, True, 4))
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

    def test_group_window(self):
        self.assertEqual(self.post({'action': 'settings', 'group_min': 15})['settings']['group_min'], 15)
        self.refused({'action': 'settings', 'group_min': 0})


if __name__ == '__main__':
    unittest.main()
