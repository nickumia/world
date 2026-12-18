"""Checklist spaces, codes, status, links, import and export: python3 -m unittest discover -p 'test_*.py' (in infra/lifegrowth)

All names here are made up.
"""
import json
import unittest
from unittest import mock

from test_checklist_sharing import MOM, OWNER, FakeTable
from test_nutrition_storage import FakeS3, lf


class SpacesTest(unittest.TestCase):
    def setUp(self):
        self.s3 = FakeS3()
        table = FakeTable([{'email': 'mom@example.com', 'name': 'Mom', 'tools': ['checklist']}])
        for p in (mock.patch.object(lf, 's3', self.s3), mock.patch.object(lf, '_users_table', table),
                  mock.patch.dict(lf._people_cache, {'at': 0, 'people': None})):
            p.start()
            self.addCleanup(p.stop)

    def get(self, user=OWNER, query=None):
        r = lf.handle_checklist({'httpMethod': 'GET', 'queryStringParameters': query}, {}, user)
        return r['statusCode'], json.loads(r['body'])

    def post(self, body, user=OWNER):
        r = lf.handle_checklist({'httpMethod': 'POST', 'body': json.dumps(body)}, {}, user)
        return r['statusCode'], json.loads(r['body'])

    def ok(self, body, user=OWNER):
        status, doc = self.post(body, user)
        self.assertEqual(status, 200, doc)
        return doc

    def space(self, name='Garden club'):
        doc = self.ok({'action': 'save_space', 'space': {'name': name, 'description': 'Plots and seeds',
                                                          'links': [{'label': 'Plan', 'url': 'https://example.com/plan'}]}})
        return next(sp for sp in doc['spaces'] if sp['name'] == name)

    def item(self, name, **extra):
        doc = self.ok({'action': 'save_item', 'item': {'name': name, 'recurrence': {'type': 'once'}, **extra}})
        return next(i for i in doc['items'] if i['name'] == name)

    # ---- the file and old items ------------------------------------------------
    def test_old_files_load_and_keep_their_items_as_they_were(self):
        old = {'id': 'a', 'name': 'Water plants', 'area': '', 'notes': '', 'recurrence': {'type': 'interval', 'days': 3},
               'since': None, 'done': [], 'archived': False}
        self.s3.objects['users/111/checklist.json'] = json.dumps({'items': [old]}).encode()
        _, doc = self.get()
        self.assertEqual(doc['spaces'], [])
        self.assertEqual(doc['items'], [old])
        doc = self.ok({'action': 'save_item', 'item': {k: old[k] for k in ('id', 'name', 'area', 'notes', 'recurrence', 'since')}})
        self.assertEqual(set(doc['items'][0]) - set(old), set())     # no empty new fields added

    def test_an_older_page_saving_an_item_keeps_its_new_fields(self):
        sp = self.space()
        it = self.item('Order seeds', space=sp['id'], code='G1', status='waiting', waiting_on='catalog',
                       links=[{'label': 'Shop', 'url': 'https://example.com/seeds'}])
        doc = self.ok({'action': 'save_item', 'item': {'id': it['id'], 'name': 'Order seeds soon', 'recurrence': {'type': 'once'}}})
        saved = doc['items'][0]
        self.assertEqual((saved['name'], saved['space'], saved['code'], saved['status'], saved['waiting_on']),
                         ('Order seeds soon', sp['id'], 'G1', 'waiting', 'catalog'))
        self.assertEqual(saved['links'], [{'label': 'Shop', 'url': 'https://example.com/seeds'}])

    # ---- spaces ----------------------------------------------------------------
    def test_space_is_saved_renamed_and_archived(self):
        sp = self.space()
        self.assertTrue(sp['id'].startswith('sp_'))
        self.assertEqual(sp['links'], [{'label': 'Plan', 'url': 'https://example.com/plan'}])
        doc = self.ok({'action': 'save_space', 'space': {'id': sp['id'], 'name': 'Allotment'}})
        self.assertEqual(doc['spaces'][0]['name'], 'Allotment')
        doc = self.ok({'action': 'archive_space', 'space_id': sp['id'], 'archived': True})
        self.assertTrue(doc['spaces'][0]['archived'])

    def test_space_needs_a_name(self):
        status, body = self.post({'action': 'save_space', 'space': {'name': '  '}})
        self.assertEqual((status, body['error']), (400, 'space name is required'))

    def test_items_only_go_in_a_space_that_exists(self):
        status, body = self.post({'action': 'save_item', 'item': {'name': 'X', 'recurrence': {'type': 'once'}, 'space': 'sp_nope'}})
        self.assertEqual((status, body['error']), (400, 'Unknown space'))

    def test_item_moves_between_a_space_and_the_main_list(self):
        sp = self.space()
        it = self.item('Order seeds', space=sp['id'])
        doc = self.ok({'action': 'save_item', 'item': {'id': it['id'], 'name': it['name'], 'recurrence': it['recurrence'], 'space': None}})
        self.assertNotIn('space', doc['items'][0])

    def test_space_is_deleted_only_when_empty(self):
        sp = self.space()
        it = self.item('Order seeds', space=sp['id'])
        status, body = self.post({'action': 'delete_space', 'space_id': sp['id']})
        self.assertEqual((status, body['error']), (400, 'Move or delete its items first'))
        self.ok({'action': 'delete_item', 'item_id': it['id']})
        doc = self.ok({'action': 'delete_space', 'space_id': sp['id']})
        self.assertEqual(doc['spaces'], [])

    def test_space_items_still_check_off_and_recur_as_usual(self):
        sp = self.space()
        doc = self.ok({'action': 'save_item', 'item': {'name': 'Turn compost', 'space': sp['id'],
                                                       'recurrence': {'type': 'interval', 'days': 7}}})
        it = doc['items'][0]
        doc = self.ok({'action': 'done', 'item_id': it['id']})
        self.assertEqual(len(doc['items'][0]['done']), 1)
        self.assertFalse(doc['items'][0]['archived'])

    # ---- codes -----------------------------------------------------------------
    def test_codes_are_unique_within_one_list_only(self):
        a, b = self.space('A'), self.space('B')
        self.item('One', space=a['id'], code='X1')
        self.item('Two', space=b['id'], code='X1')            # another space: fine
        self.item('Three', code='X1')                         # the main list: fine
        status, body = self.post({'action': 'save_item', 'item': {'name': 'Four', 'recurrence': {'type': 'once'},
                                                                  'space': a['id'], 'code': 'x1'}})
        self.assertEqual((status, body['error']), (400, 'Code x1 is already used by "One"'))

    def test_code_keeps_its_own_code_on_save(self):
        it = self.item('One', code='A1')
        self.ok({'action': 'save_item', 'item': {'id': it['id'], 'name': 'One', 'recurrence': {'type': 'once'}, 'code': 'A1'}})

    def test_code_shape(self):
        status, body = self.post({'action': 'save_item', 'item': {'name': 'X', 'recurrence': {'type': 'once'}, 'code': 'A 1'}})
        self.assertEqual(status, 400)
        self.assertIn('letters, digits', body['error'])

    # ---- status ----------------------------------------------------------------
    def test_status_only_on_one_offs(self):
        status, body = self.post({'action': 'save_item', 'item': {'name': 'X', 'recurrence': {'type': 'daily'}, 'status': 'waiting'}})
        self.assertEqual((status, body['error']), (400, 'Only one-offs can have a status'))
        status, body = self.post({'action': 'save_item', 'item': {'name': 'X', 'recurrence': {'type': 'once'}, 'status': 'late'}})
        self.assertEqual(status, 400)

    def test_to_do_is_no_status_and_waiting_on_needs_waiting(self):
        it = self.item('X', status='todo', waiting_on='someone')
        self.assertNotIn('status', it)
        self.assertNotIn('waiting_on', it)

    def test_done_and_obe_clear_the_status(self):
        a = self.item('A', status='waiting', waiting_on='a reply')
        b = self.item('B', status='in_progress')
        doc = self.ok({'action': 'done', 'item_id': a['id']})
        doc = self.ok({'action': 'obe', 'item_id': b['id']})
        for it in doc['items']:
            self.assertNotIn('status', it)
            self.assertNotIn('waiting_on', it)

    # ---- links -----------------------------------------------------------------
    def test_links_must_be_http(self):
        for url in ('javascript:alert(1)', 'data:text/html,hi', 'ftp://example.com/x', 'https://', 'https://exa mple.com'):
            status, body = self.post({'action': 'save_item', 'item': {'name': 'X', 'recurrence': {'type': 'once'},
                                                                      'links': [{'label': 'x', 'url': url}]}})
            self.assertEqual((status, body['error']), (400, 'links must be http or https addresses'), url)

    def test_link_label_defaults_to_the_host(self):
        it = self.item('X', links=[{'url': 'https://example.com/a'}])
        self.assertEqual(it['links'], [{'label': 'example.com', 'url': 'https://example.com/a'}])

    def test_at_most_ten_links(self):
        links = [{'label': str(n), 'url': f'https://example.com/{n}'} for n in range(11)]
        status, body = self.post({'action': 'save_item', 'item': {'name': 'X', 'recurrence': {'type': 'once'}, 'links': links}})
        self.assertEqual((status, body['error']), (400, 'at most 10 links'))

    # ---- import ----------------------------------------------------------------
    def test_import_adds_and_updates_by_code_and_never_deletes(self):
        sp = self.space()
        keep = self.item('Not in the import', space=sp['id'], code='Z9')
        old = self.item('Old name', space=sp['id'], code='G1', notes='keep me')
        main = self.item('Main list G1', code='G1')
        doc = self.ok({'action': 'import_items', 'space_id': sp['id'], 'items': [
            {'code': 'g1', 'name': 'New name', 'status': 'waiting', 'waiting_on': 'the council'},
            {'code': 'G2', 'name': 'Buy a hose', 'area': 'Tools', 'due': '2027-03-01',
             'links': [{'label': 'Shop', 'url': 'https://example.com/hose'}]},
            {'name': 'No code, always new'},
        ]})
        by = {i['name']: i for i in doc['items']}
        self.assertEqual(len(doc['items']), 5)
        self.assertEqual(by['New name']['id'], old['id'])
        self.assertEqual((by['New name']['notes'], by['New name']['status']), ('keep me', 'waiting'))
        self.assertEqual(by['New name']['code'], 'G1')                  # matched as g1, spelling kept
        self.assertEqual(by['Main list G1']['id'], main['id'])          # other lists untouched
        self.assertEqual(by['Not in the import']['id'], keep['id'])
        hose = by['Buy a hose']
        self.assertEqual((hose['space'], hose['code'], hose['area']), (sp['id'], 'G2', 'Tools'))
        self.assertEqual(hose['recurrence'], {'type': 'once', 'due': '2027-03-01', 'remind_days': lf.DEFAULT_REMIND_DAYS})
        self.assertEqual(by['No code, always new']['space'], sp['id'])

    def test_one_bad_entry_refuses_the_whole_import(self):
        sp = self.space()
        before = self.item('Before', space=sp['id'], code='G1')
        status, body = self.post({'action': 'import_items', 'space_id': sp['id'], 'items': [
            {'code': 'G1', 'name': 'Changed'},
            {'code': 'G2', 'name': 'Bad link', 'links': [{'url': 'javascript:x'}]},
        ]})
        self.assertEqual(status, 400)
        self.assertEqual(body['error'], 'Item 2 (G2): links must be http or https addresses')
        _, doc = self.get()
        self.assertEqual([i['name'] for i in doc['items']], [before['name']])

    def test_import_refuses_repeated_codes_and_unknown_spaces(self):
        sp = self.space()
        status, body = self.post({'action': 'import_items', 'space_id': sp['id'],
                                  'items': [{'code': 'A', 'name': 'a'}, {'code': 'a', 'name': 'b'}]})
        self.assertEqual((status, body['error']), (400, 'Item 2 (a): code a appears twice in this import'))
        status, body = self.post({'action': 'import_items', 'space_id': 'sp_nope', 'items': [{'name': 'a'}]})
        self.assertEqual((status, body['error']), (400, 'Unknown space'))

    def test_import_needs_names_for_new_items(self):
        sp = self.space()
        status, body = self.post({'action': 'import_items', 'space_id': sp['id'], 'items': [{'code': 'Q1'}]})
        self.assertEqual((status, body['error']), (400, 'Item 1 (Q1): name is required'))

    # ---- privacy ---------------------------------------------------------------
    def test_shared_copies_carry_none_of_the_new_fields(self):
        sp = self.space()
        it = self.item('Order seeds', space=sp['id'], code='G1', status='waiting', waiting_on='catalog',
                       links=[{'label': 'Shop', 'url': 'https://example.com/seeds'}],
                       share=[{'email': 'mom@example.com', 'notes': True, 'history': True}])
        self.assertEqual(it['code'], 'G1')
        self.post({'action': 'share_from', 'from': OWNER['sub'], 'choice': 'shown'}, user=MOM)
        _, hers = self.get(MOM)
        copy = hers['shared_with_me'][0]['items'][0]
        for key in ('space', 'code', 'status', 'waiting_on', 'links'):
            self.assertNotIn(key, copy)

    def test_export_is_just_my_own_file(self):
        sp = self.space()
        self.item('Mine', space=sp['id'])
        self.ok({'action': 'save_item', 'item': {'name': 'Hers', 'recurrence': {'type': 'once'}}}, MOM)
        status, doc = self.get(query={'export': '1'})
        self.assertEqual(status, 200)
        self.assertEqual([i['name'] for i in doc['items']], ['Mine'])
        self.assertEqual([s['name'] for s in doc['spaces']], ['Garden club'])
        self.assertNotIn('people', doc)
        self.assertNotIn('shared_with_me', doc)


if __name__ == '__main__':
    unittest.main()
