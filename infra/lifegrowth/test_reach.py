"""Reach counts (#263): python3 -m unittest discover -p 'test_*.py' (in infra/lifegrowth)"""
import json
import unittest
from unittest import mock

from test_nutrition_storage import FakeS3, lf

USER = {'email': 'sam@example.com', 'sub': '1234', 'role': 'member', 'tools': ['reach']}
A, B, C = 'a' * 16, 'b' * 16, 'c' * 16
KEY, OTHER_KEY = '1' * 16, '2' * 16


class ReachTest(unittest.TestCase):
    def setUp(self):
        self.s3 = FakeS3()
        p = mock.patch.object(lf, 's3', self.s3)
        p.start()
        self.addCleanup(p.stop)

    def call(self, method, body=None, query=None, status=200):
        res = lf.handle_reach({'httpMethod': method, 'body': json.dumps(body) if body is not None else None,
                               'queryStringParameters': query}, {}, USER)
        self.assertEqual(res['statusCode'], status, res['body'])
        return json.loads(res['body'])

    def imp(self, source, start, end, days, chat=None, status=200, key=KEY):
        one = {'source': source, 'from': start, 'to': end, 'days': days, **({'chat': chat} if chat else {})}
        return self.call('POST', {'action': 'import', 'key': key, 'imports': [one]}, status=status)

    def days(self, doc, source):
        """The answer's packed days, opened up."""
        return lf._reach_doc(doc)['sources'][source]['days']

    def test_empty_to_start(self):
        doc = self.call('GET')
        self.assertEqual(self.days(doc, 'instagram'), {})
        self.assertIsNone(doc['backup_at'])

    def test_overlapping_downloads_replace_not_add(self):
        self.imp('instagram', '2026-12-01', '2026-12-10', {'2026-12-01': {A: 5}, '2026-12-10': {A: 2, B: 1}})
        doc = self.imp('instagram', '2026-12-10', '2026-12-20', {'2026-12-10': {A: 4}, '2026-12-20': {C: 3}})
        self.assertEqual(self.days(doc, 'instagram'),
                         {'2026-12-01': {A: 5}, '2026-12-10': {A: 4, B: 1}, '2026-12-20': {C: 3}})

    def test_a_day_with_nothing_in_the_new_download_is_cleared(self):
        self.imp('youtube', '2026-12-01', '2026-12-05', {'2026-12-03': {A: 7}})
        doc = self.imp('youtube', '2026-12-01', '2026-12-05', {'2026-12-04': {A: 1}})
        self.assertEqual(self.days(doc, 'youtube'), {'2026-12-04': {A: 1}})

    def test_android_screen_time_is_kept_like_any_source(self):
        self.imp('android_minutes', '2026-12-01', '2026-12-02', {'2026-12-01': {A: 95, B: 3}, '2026-12-02': {A: 1440}})
        self.imp('android_opens', '2026-12-01', '2026-12-02', {'2026-12-01': {C: 40}})
        doc = self.imp('android_minutes', '2026-12-02', '2026-12-03', {'2026-12-02': {A: 20}, '2026-12-03': {B: 7}})
        self.assertEqual(self.days(doc, 'android_minutes'), {'2026-12-01': {A: 95, B: 3}, '2026-12-02': {A: 1440}, '2026-12-03': {B: 7}})
        self.assertEqual(self.days(doc, 'android_opens'), {'2026-12-01': {C: 40}})
        self.assertEqual(self.days(doc, 'instagram'), {})
        doc = self.call('POST', {'action': 'delete_source', 'source': 'android_minutes'})
        self.assertEqual(self.days(doc, 'android_minutes'), {})
        self.assertEqual(self.days(doc, 'android_opens'), {'2026-12-01': {C: 40}})

    def test_a_whatsapp_chat_replaces_only_itself(self):
        self.imp('whatsapp', '2026-12-01', '2026-12-02', {'2026-12-01': {A: 10}, '2026-12-02': {A: 3}}, chat=A)
        self.imp('whatsapp', '2026-12-01', '2026-12-01', {'2026-12-01': {B: 4}}, chat=B)
        doc = self.imp('whatsapp', '2026-12-01', '2026-12-02', {'2026-12-02': {A: 5}}, chat=A)
        self.assertEqual(self.days(doc, 'whatsapp'), {'2026-12-01': {B: 4}, '2026-12-02': {A: 5}})
        self.assertEqual(doc['sources']['whatsapp']['imports'][-1]['chat'], A)

    def test_an_older_downloads_partial_last_day_keeps_the_fuller_one(self):
        self.imp('youtube', '2026-12-01', '2026-12-20', {'2026-12-10': {A: 9}, '2026-12-20': {A: 1}})
        doc = self.imp('youtube', '2026-12-01', '2026-12-10', {'2026-12-05': {B: 2}, '2026-12-10': {A: 2}})
        self.assertEqual(self.days(doc, 'youtube'), {'2026-12-05': {B: 2}, '2026-12-10': {A: 9}, '2026-12-20': {A: 1}})
        # A newer download still fills in its predecessor's last day.
        doc = self.imp('youtube', '2026-12-20', '2026-12-21', {'2026-12-20': {A: 6}})
        self.assertEqual(self.days(doc, 'youtube')['2026-12-20'], {A: 6})

    def test_an_older_download_keeps_its_last_day_when_nothing_else_covers_it(self):
        self.imp('youtube', '2026-12-10', '2026-12-20', {'2026-12-10': {A: 1}, '2026-12-20': {A: 1}})
        doc = self.imp('youtube', '2026-12-01', '2026-12-05', {'2026-12-01': {A: 3}, '2026-12-05': {A: 9}})
        self.assertEqual(self.days(doc, 'youtube')['2026-12-05'], {A: 9})

    def test_a_cut_off_first_day_keeps_the_fuller_count(self):
        # WhatsApp exports only a long chat's newest messages, so the file can start mid-day.
        self.imp('whatsapp', '2026-12-01', '2026-12-20', {'2026-12-05': {A: 200}}, chat=A)
        doc = self.imp('whatsapp', '2026-12-05', '2026-12-21', {'2026-12-05': {A: 15}, '2026-12-21': {A: 2}}, chat=A)
        self.assertEqual(self.days(doc, 'whatsapp')['2026-12-05'], {A: 200})

    def test_the_same_range_again_is_a_correction(self):
        self.imp('whatsapp', '2026-12-01', '2026-12-02', {'2026-12-01': {A: 10}, '2026-12-02': {A: 8}}, chat=A)
        doc = self.imp('whatsapp', '2026-12-01', '2026-12-02', {'2026-12-01': {A: 6}}, chat=A)
        self.assertEqual(self.days(doc, 'whatsapp'), {'2026-12-01': {A: 6}})

    def test_a_long_history_in_pieces_equals_the_whole(self):
        self.imp('youtube', '2022-01-01', '2024-03-10', {'2022-01-01': {A: 1}, '2024-03-10': {A: 2}})
        doc = self.imp('youtube', '2024-03-11', '2026-05-19', {'2024-03-11': {A: 3}, '2026-05-19': {B: 4}})
        self.assertEqual(self.days(doc, 'youtube'),
                         {'2022-01-01': {A: 1}, '2024-03-10': {A: 2}, '2024-03-11': {A: 3}, '2026-05-19': {B: 4}})

    def test_ids_from_another_device_are_refused_until_the_counts_are_gone(self):
        self.imp('youtube', '2026-12-01', '2026-12-01', {'2026-12-01': {A: 1}})
        body = self.imp('youtube', '2026-12-01', '2026-12-01', {'2026-12-01': {B: 1}}, key=OTHER_KEY, status=409)
        self.assertTrue(body['other_device'])
        self.assertEqual(self.days(self.call('GET'), 'youtube'), {'2026-12-01': {A: 1}})
        self.call('POST', {'action': 'delete_source', 'source': 'youtube'})
        doc = self.imp('youtube', '2026-12-01', '2026-12-01', {'2026-12-01': {B: 1}}, key=OTHER_KEY)
        self.assertEqual(doc['key'], OTHER_KEY)

    def test_one_save_is_kept_whole_or_not_at_all(self):
        def one(chat, days):
            return {'source': 'whatsapp', 'from': '2026-12-01', 'to': '2026-12-02', 'chat': chat, 'days': days}
        good, bad = one(A, {'2026-12-01': {A: 1}}), one(B, {'2026-12-01': {B: 'many'}})
        self.call('POST', {'action': 'import', 'key': KEY, 'imports': [good, bad]}, status=400)
        self.assertEqual(self.s3.objects, {})
        doc = self.call('POST', {'action': 'import', 'key': KEY, 'imports': [good, one(B, {'2026-12-01': {B: 2}})]})
        self.assertEqual(self.days(doc, 'whatsapp'), {'2026-12-01': {A: 1, B: 2}})
        for imports in (None, [], ['x'], [good] * 201):
            self.call('POST', {'action': 'import', 'key': KEY, 'imports': imports}, status=400)

    def test_the_log_keeps_every_chat_and_drops_covered_imports(self):
        for i in range(60):
            chat = f'{i:016x}'
            self.imp('whatsapp', '2026-12-01', '2026-12-02', {'2026-12-01': {chat: 1}}, chat=chat)
            doc = self.imp('whatsapp', '2026-12-01', '2026-12-03', {'2026-12-01': {chat: 1}}, chat=chat)
        log = doc['sources']['whatsapp']['imports']
        self.assertEqual((len(log), {i['to'] for i in log}), (60, {'2026-12-03'}))

    def test_saved_packed_and_read_back_the_same(self):
        days = {'2026-12-01': {A: 5, B: 1}, '2026-12-02': {B: 7}}
        doc = self.imp('instagram', '2026-12-01', '2026-12-02', days)
        self.assertEqual(doc['sources']['instagram']['ids'], [A, B])
        self.assertEqual(doc['sources']['instagram']['days'], {'2026-12-01': [0, 5, 1, 1], '2026-12-02': [1, 7]})
        self.assertEqual(self.days(self.call('GET'), 'instagram'), days)
        self.assertEqual(self.days(self.call('GET', query={'export': '1'}), 'instagram'), days)

    def test_a_chats_partial_day_only_looks_at_that_chat(self):
        self.imp('whatsapp', '2026-12-01', '2026-12-09', {'2026-12-09': {B: 1}}, chat=B)
        self.imp('whatsapp', '2026-12-01', '2026-12-05', {'2026-12-05': {A: 3}}, chat=A)
        doc = self.imp('whatsapp', '2026-12-01', '2026-12-05', {'2026-12-05': {A: 4}}, chat=A)
        self.assertEqual(self.days(doc, 'whatsapp')['2026-12-05'], {A: 4})

    def test_instagram_views_and_messages_are_replaced_apart(self):
        self.imp('instagram', '2026-11-01', '2026-11-30', {'2026-11-15': {A: 9}})
        doc = self.imp('instagram_dm', '2025-01-01', '2026-12-20', {'2026-11-15': {B: 2}})
        self.assertEqual(self.days(doc, 'instagram'), {'2026-11-15': {A: 9}})
        self.assertEqual(self.days(doc, 'instagram_dm'), {'2026-11-15': {B: 2}})

    def test_whatsapp_needs_one_chat_and_only_that_chat(self):
        self.imp('whatsapp', '2026-12-01', '2026-12-01', {'2026-12-01': {A: 1}}, status=400)
        self.imp('whatsapp', '2026-12-01', '2026-12-01', {'2026-12-01': {B: 1}}, chat=A, status=400)
        self.imp('instagram', '2026-12-01', '2026-12-01', {'2026-12-01': {A: 1}}, chat=A, status=400)

    def test_bad_input_is_refused(self):
        self.imp('tiktok', '2026-12-01', '2026-12-01', {}, status=400)
        self.imp('instagram', '2026-12-05', '2026-12-01', {}, status=400)
        self.imp('instagram', '2026-12-01', '2026-12-02', {'2026-12-03': {A: 1}}, status=400)
        self.imp('instagram', '2026-12-01', '2026-12-01', {'2026-12-01': {'Mom': 1}}, status=400)
        self.imp('instagram', '2026-12-01', '2026-12-01', {'2026-12-01': {A: 0}}, status=400)
        self.imp('instagram', '2026-12-01', '2026-12-01', {'2026-12-01': {A: True}}, status=400)
        self.imp('instagram', '2024-01-01', '2026-12-01', {}, status=400)       # too long a span
        self.assertNotIn('users/1234/reach.json', self.s3.objects)

    def test_backup_is_kept_apart_and_can_be_deleted(self):
        doc = self.call('POST', {'action': 'backup', 'data': '{"tags": "here"}'})
        self.assertNotIn('backup', doc)
        self.assertIsNotNone(doc['backup_at'])
        self.assertEqual(self.call('GET', query={'backup': '1'})['backup']['data'], '{"tags": "here"}')
        doc = self.call('POST', {'action': 'delete_backup'})
        self.assertIsNone(doc['backup_at'])
        self.assertIsNone(self.call('GET', query={'backup': '1'})['backup'])

    def test_delete_source_and_everything(self):
        self.imp('youtube', '2026-12-01', '2026-12-01', {'2026-12-01': {A: 1}})
        self.imp('instagram', '2026-12-01', '2026-12-01', {'2026-12-01': {A: 1}})
        doc = self.call('POST', {'action': 'delete_source', 'source': 'youtube'})
        self.assertEqual(self.days(doc, 'youtube'), {})
        self.assertEqual(len(self.days(doc, 'instagram')), 1)
        self.call('POST', {'action': 'delete_all_data'}, status=400)
        doc = self.call('POST', {'action': 'delete_all_data', 'confirm': 'delete'})
        self.assertEqual(self.days(doc, 'instagram'), {})

    def test_a_save_that_races_another_tries_again(self):
        self.imp('youtube', '2026-12-01', '2026-12-01', {'2026-12-01': {A: 1}})
        key = 'users/1234/reach.json'
        other = json.loads(self.s3.objects[key])
        other['backup'] = {'at': 'then', 'data': 'saved meanwhile'}
        self.s3.race.append(lambda: self.s3.objects.__setitem__(key, json.dumps(other).encode()))
        doc = self.imp('instagram', '2026-12-01', '2026-12-01', {'2026-12-01': {B: 2}})
        self.assertEqual(doc['backup_at'], 'then')
        self.assertEqual(self.days(doc, 'youtube'), {'2026-12-01': {A: 1}})

    def test_the_file_holds_no_names(self):
        self.imp('instagram', '2026-12-01', '2026-12-01', {'2026-12-01': {A: 3}})
        saved = self.s3.objects['users/1234/reach.json'].decode()
        self.assertNotIn('sam@example.com', saved)

    def test_after_access_ends_delete_erases_reach_and_nothing_else(self):
        # The "delete it for good" button people see once their access ended.
        self.imp('youtube', '2026-12-01', '2026-12-01', {'2026-12-01': {A: 1}})
        checklist = json.dumps({'items': [{'id': 'x'}]}).encode()
        self.s3.objects['users/1234/checklist.json'] = checklist
        event = {'httpMethod': 'POST', 'resource': '/reach', 'headers': {},
                 'body': json.dumps({'action': 'delete_all_data', 'confirm': 'delete'})}
        ended = dict(USER, tools=['nutrition'])
        with mock.patch.object(lf, 'authenticate', return_value=(ended, None)), \
                mock.patch.object(lf, 'take_request', return_value=0):
            res = lf.handle_request(event, None)
        self.assertEqual((res['statusCode'], json.loads(res['body'])), (200, {'ok': True}))
        self.assertEqual(self.days(self.call('GET'), 'youtube'), {})
        self.assertEqual(self.s3.objects['users/1234/checklist.json'], checklist)

    def test_path_routes_to_reach_and_members_need_it(self):
        self.assertEqual(lf.tool_for_path('/prod/reach'), 'reach')
        self.assertTrue(lf.can_use(USER, 'reach'))
        self.assertFalse(lf.can_use(dict(USER, tools=['checklist']), 'reach'))


if __name__ == '__main__':
    unittest.main()
