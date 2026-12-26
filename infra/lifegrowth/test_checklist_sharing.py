"""Per-user checklist and sharing: python3 -m unittest discover -p 'test_*.py' (in infra/lifegrowth)"""
import json
import unittest
from unittest import mock

from test_nutrition_storage import FakeS3, lf

OWNER = {'email': 'owner@example.com', 'sub': '111', 'name': 'Owner', 'role': 'owner', 'tools': list(lf.TOOLS)}
MOM = {'email': 'mom@example.com', 'sub': '333', 'name': 'Mom', 'role': 'member', 'tools': ['checklist']}
SAM = {'email': 'sam@example.com', 'sub': '222', 'name': 'Sam', 'role': 'member', 'tools': ['nutrition']}


class FakeTable:
    def __init__(self, items):
        self.items = items

    def scan(self, **_):
        return {'Items': [dict(i) for i in self.items]}

    def get_item(self, Key, **_):
        found = [dict(i) for i in self.items if i['email'] == Key['email']]
        return {'Item': found[0]} if found else {}


class ChecklistTest(unittest.TestCase):
    def setUp(self):
        self.s3 = FakeS3()
        table = FakeTable([{'email': 'mom@example.com', 'name': 'Mom', 'tools': ['checklist']},
                           {'email': 'sam@example.com', 'name': 'Sam', 'tools': ['nutrition']}])
        for p in (mock.patch.object(lf, 's3', self.s3), mock.patch.object(lf, '_users_table', table),
                  mock.patch.dict(lf._people_cache, {'at': 0, 'people': None}), mock.patch.dict(lf._members, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        # Mom has said yes to seeing what the owner shares (see test_new_sharers_wait_for_a_yes).
        self.post(MOM, {'action': 'share_from', 'from': OWNER['sub'], 'choice': 'shown'})

    def get(self, user):
        r = lf.handle_checklist({'httpMethod': 'GET'}, {}, user)
        return r['statusCode'], json.loads(r['body'])

    def post(self, user, body):
        r = lf.handle_checklist({'httpMethod': 'POST', 'body': json.dumps(body)}, {}, user)
        return r['statusCode'], json.loads(r['body'])

    def add(self, user, name, **extra):
        item = {'name': name, 'recurrence': {'type': 'interval', 'days': 10}, 'notes': 'private note', **extra}
        _, doc = self.post(user, {'action': 'save_item', 'item': item})
        return next(i for i in doc['items'] if i['name'] == name)

    def test_owner_list_moves_from_the_single_user_file(self):
        self.s3.objects[lf.CHECKLIST_FILE] = json.dumps({'items': [{'id': 'a', 'name': 'Old'}]}).encode()
        status, doc = self.get(OWNER)
        self.assertEqual(status, 200)
        self.assertEqual([i['name'] for i in doc['items']], ['Old'])
        self.assertIn('users/111/checklist.json', self.s3.objects)
        self.assertIn(lf.CHECKLIST_FILE, self.s3.objects)       # left in place

    def test_lists_are_private_per_person(self):
        self.s3.objects[lf.CHECKLIST_FILE] = json.dumps({'items': [{'id': 'a', 'name': 'Old'}]}).encode()
        self.add(MOM, 'Water plants')
        _, mine = self.get(OWNER)
        _, hers = self.get(MOM)
        self.assertEqual([i['name'] for i in mine['items']], ['Old'])
        self.assertEqual([i['name'] for i in hers['items']], ['Water plants'])   # no migration for members

    def shared_with(self, user):
        return [i['name'] for f in self.get(user)[1]['shared_with_me'] for i in f['items']]

    def test_shared_items_stop_showing_when_the_sharers_access_ends(self):
        self.add(MOM, 'Water plants', share=[{'email': 'owner@example.com'}])
        self.post(OWNER, {'action': 'share_from', 'from': MOM['sub'], 'choice': 'shown'})
        self.assertEqual(self.shared_with(OWNER), ['Water plants'])
        for change in ({'tools': ['nutrition']}, {'disabled': True}):
            with mock.patch.dict(lf._users_table.items[0], change):
                lf._members.clear()
                self.assertEqual(self.shared_with(OWNER), [])
        lf._members.clear()
        self.assertEqual(self.shared_with(OWNER), ['Water plants'])   # back once they have access again

    def test_delete_all_clears_the_list_and_what_was_shared(self):
        self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com'}])
        self.add(MOM, 'Water plants')
        self.assertEqual(self.post(OWNER, {'action': 'delete_all_data'})[0], 400)   # not confirmed
        self.assertEqual(self.shared_with(MOM), ['Pool filter'])
        status, doc = self.post(OWNER, {'action': 'delete_all_data', 'confirm': 'delete'})
        self.assertEqual((status, doc['items'], doc['contacts']), (200, [], []))
        self.assertEqual(self.shared_with(MOM), [])
        self.assertNotIn(b'Pool filter', b''.join(self.s3.objects.values()))
        self.assertEqual([i['name'] for i in self.get(MOM)[1]['items']], ['Water plants'])

    def test_delete_all_keeps_the_list_if_a_shared_copy_cannot_be_cleared(self):
        self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com'}])
        with mock.patch.object(lf, 'sync_shares', return_value=False):
            self.assertEqual(self.post(OWNER, {'action': 'delete_all_data', 'confirm': 'delete'})[0], 409)
        self.assertEqual([i['name'] for i in self.get(OWNER)[1]['items']], ['Pool filter'])   # so it can be tried again

    def test_nobody_sees_who_else_uses_the_checklist(self):
        _, doc = self.get(MOM)
        self.assertNotIn('people', doc)
        self.assertEqual(doc['contacts'], [])

    def test_sharing_remembers_who_for_next_time(self):
        self.add(OWNER, 'Pool filter', share=[{'email': ' Mom@Example.com '}])
        _, doc = self.get(OWNER)
        # No name from the invite list: it would show that she's a member.
        self.assertEqual(doc['contacts'], [{'email': 'mom@example.com', 'name': 'mom@example.com'}])
        it = next(i for i in doc['items'] if i['name'] == 'Pool filter')
        self.post(OWNER, {'action': 'save_item', 'item': {**it, 'share': []}})
        self.assertEqual(self.get(OWNER)[1]['contacts'][0]['email'], 'mom@example.com')   # still offered after un-sharing
        _, doc = self.post(OWNER, {'action': 'forget_contact', 'email': 'mom@example.com'})
        self.assertEqual(doc['contacts'], [])

    def test_sharing_sends_name_and_status_only(self):
        it = self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com'}])
        self.post(OWNER, {'action': 'done', 'item_id': it['id']})
        _, hers = self.get(MOM)
        [frm] = hers['shared_with_me']
        self.assertEqual(frm['name'], 'Owner')
        [copy] = frm['items']
        self.assertEqual(copy['name'], 'Pool filter')
        self.assertTrue(copy['last_done'])
        self.assertNotIn('notes', copy)
        self.assertNotIn('done', copy)
        self.assertEqual(hers['items'], [])                      # nothing lands in her own list

    def test_notes_and_history_only_when_chosen(self):
        it = self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com', 'notes': True, 'history': True}])
        self.post(OWNER, {'action': 'done', 'item_id': it['id']})
        _, hers = self.get(MOM)
        copy = hers['shared_with_me'][0]['items'][0]
        self.assertEqual(copy['notes'], 'private note')
        self.assertEqual(len(copy['done']), 1)

    def test_unsharing_and_deleting_clear_the_copy(self):
        it = self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com'}])
        self.post(OWNER, {'action': 'save_item', 'item': {**it, 'share': []}})
        self.assertEqual(self.get(MOM)[1]['shared_with_me'], [])
        it = self.add(OWNER, 'Sheets', share=[{'email': 'mom@example.com'}])
        self.post(OWNER, {'action': 'delete_item', 'item_id': it['id']})
        self.assertEqual(self.get(MOM)[1]['shared_with_me'], [])

    def test_editing_without_share_keeps_it(self):
        it = self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com'}])
        item = {k: it[k] for k in ('id', 'recurrence', 'notes')}
        self.post(OWNER, {'action': 'save_item', 'item': {**item, 'name': 'Pool filter (big)'}})
        self.assertEqual(self.get(MOM)[1]['shared_with_me'][0]['items'][0]['name'], 'Pool filter (big)')

    def test_sharing_never_says_who_uses_the_checklist(self):
        # Sam doesn't use the checklist and the stranger isn't invited: the
        # answer looks the same as for Mom, but only Mom gets a copy.
        for email in ('sam@example.com', 'stranger@example.com', 'mom@example.com'):
            status, body = self.post(OWNER, {'action': 'save_item', 'item': {
                'name': 'X ' + email, 'recurrence': {'type': 'daily'}, 'share': [{'email': email}]}})
            self.assertEqual(status, 200, email)
            self.assertNotIn('share_skipped', body)
            item = next(i for i in body['items'] if i['name'] == 'X ' + email)
            self.assertEqual([sh['email'] for sh in item['share']], [email])
            self.assertEqual(next(c for c in body['contacts'] if c['email'] == email)['name'], email)
        self.assertNotIn(lf.inbox_key('stranger@example.com'), self.s3.objects)
        self.assertNotIn(lf.inbox_key('sam@example.com'), self.s3.objects)
        self.assertEqual([i['name'] for i in self.get(MOM)[1]['shared_with_me'][0]['items']], ['X mom@example.com'])

    def test_new_sharers_wait_for_a_yes(self):
        mom2 = dict(MOM, sub='444')   # someone who hasn't said yes to the owner
        it = self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com'}])
        _, doc = self.get(mom2)
        self.assertEqual(doc['shared_with_me'], [])
        self.assertEqual(doc['share_requests'], [{'id': '111', 'name': 'Owner', 'email': 'owner@example.com', 'count': 1}])
        self.assertNotIn('Pool filter', json.dumps(doc))         # no item names until she says yes
        _, doc = self.post(mom2, {'action': 'share_from', 'from': '111', 'choice': 'blocked'})
        self.assertEqual((doc['shared_with_me'], doc['share_requests']), ([], []))
        self.assertEqual([b['id'] for b in doc['share_blocked']], ['111'])
        self.post(OWNER, {'action': 'save_item', 'item': {**it, 'name': 'Pool filter 2'}})
        self.assertEqual(self.get(mom2)[1]['share_requests'], [])   # still blocked after more shares
        _, doc = self.post(mom2, {'action': 'share_from', 'from': '111', 'choice': 'shown'})
        self.assertEqual(doc['shared_with_me'][0]['items'][0]['name'], 'Pool filter 2')
        _, doc = self.post(mom2, {'action': 'share_from', 'from': '111', 'choice': None})
        self.assertEqual(len(doc['share_requests']), 1)          # asked again
        self.assertEqual(self.post(mom2, {'action': 'share_from', 'from': '../x', 'choice': 'shown'})[0], 400)

    def test_bad_email_is_refused(self):
        for email in ('', 'mom', 'mom@', '@example.com', 'a b@example.com'):
            status, _ = self.post(OWNER, {'action': 'save_item', 'item': {
                'name': 'X', 'recurrence': {'type': 'daily'}, 'share': [{'email': email}]}})
            self.assertEqual(status, 400, email)

    def test_someone_losing_access_doesnt_block_saving(self):
        it = self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com'}])
        lf._people_cache.update(at=0, people=None)
        with mock.patch.object(lf, '_users_table', FakeTable([])):
            status, body = self.post(OWNER, {'action': 'save_item', 'item': {**it, 'name': 'Pool filter 2'}})
        self.assertEqual(status, 200)
        self.assertNotIn('share_skipped', body)

    def test_archived_recurring_items_are_hidden_closed_one_offs_show_a_while(self):
        rec = self.add(OWNER, 'Wash car', share=[{'email': 'mom@example.com'}])
        self.post(OWNER, {'action': 'archive', 'item_id': rec['id'], 'archived': True})
        one = self.add(OWNER, 'Return jacket', recurrence={'type': 'once'}, share=[{'email': 'mom@example.com'}])
        self.post(OWNER, {'action': 'obe', 'item_id': one['id']})
        [copy] = self.get(MOM)[1]['shared_with_me'][0]['items']
        self.assertEqual(copy['name'], 'Return jacket')
        self.assertTrue(copy['obe_at'])

    def test_recipient_cannot_change_shared_items(self):
        it = self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com'}])
        status, _ = self.post(MOM, {'action': 'done', 'item_id': it['id']})
        self.assertEqual(status, 400)                            # not in her list
        self.assertEqual(self.s3.doc('users/111/checklist.json')['items'][0]['done'], [])

    # ---- Letting someone check an item off (LI8)
    def helped(self, name='Pool filter', **extra):
        return self.add(OWNER, name, share=[{'email': 'mom@example.com', 'check': True}], **extra)

    def check(self, user, item, action='shared_done', sharer=OWNER):
        return self.post(user, {'action': action, 'from': sharer['sub'], 'item_id': item['id']})

    def owners(self, item):
        return next(i for i in self.s3.doc('users/111/checklist.json')['items'] if i['id'] == item['id'])

    def test_someone_allowed_can_check_off_and_undo(self):
        it = self.helped()
        status, doc = self.check(MOM, it)
        self.assertEqual(status, 200)
        copy = doc['shared_with_me'][0]['items'][0]
        self.assertEqual((copy['can_check'], copy['yours'], bool(copy['last_done'])), (True, True, True))
        mine = self.owners(it)
        self.assertEqual(mine['done_by'], {mine['done'][0]: {'email': 'mom@example.com', 'name': 'Mom'}})
        status, doc = self.check(MOM, it, 'shared_undo')
        self.assertEqual(status, 200)
        self.assertNotIn('yours', doc['shared_with_me'][0]['items'][0])
        self.assertEqual(self.owners(it)['done'], [])
        self.assertNotIn('done_by', self.owners(it))

    def test_checking_off_is_off_unless_chosen(self):
        for share in ({'email': 'mom@example.com'}, {'email': 'mom@example.com', 'check': 'yes'}):
            it = self.add(OWNER, 'Pool filter', share=[share])
            self.assertFalse(it['share'][0]['check'])
            self.assertEqual(self.check(MOM, it)[0], 400)
            self.assertEqual(self.owners(it)['done'], [])

    def test_the_answer_holds_nothing_else_of_the_sharers(self):
        self.add(OWNER, 'Secret gift')
        it = self.helped()
        self.add(MOM, 'Water plants')
        _, doc = self.check(MOM, it)
        self.assertEqual([i['name'] for i in doc['items']], ['Water plants'])
        self.assertEqual(doc['me'], 'mom@example.com')
        self.assertNotIn('Secret gift', json.dumps(doc))
        self.assertNotIn('private note', json.dumps(doc['shared_with_me']))

    def test_the_sharers_list_decides_not_the_copy(self):
        it = self.helped()
        old = self.s3.objects[lf.inbox_key('mom@example.com')]
        self.post(OWNER, {'action': 'save_item', 'item': {**it, 'share': []}})
        self.s3.objects[lf.inbox_key('mom@example.com')] = old       # an out-of-date copy
        self.assertEqual(self.check(MOM, it)[0], 400)
        self.assertEqual(self.owners(it)['done'], [])

    def test_only_shared_items_of_someone_accepted(self):
        it, private = self.helped(), self.add(OWNER, 'Secret gift')
        self.assertEqual(self.check(MOM, private)[0], 400)
        self.assertEqual(self.check(MOM, {'id': 'nope'})[0], 400)
        for sub in ('999', '../111', None, MOM['sub']):
            self.assertEqual(self.post(MOM, {'action': 'shared_done', 'from': sub, 'item_id': it['id']})[0], 400)
        for choice in ('blocked', None):
            self.post(MOM, {'action': 'share_from', 'from': OWNER['sub'], 'choice': choice})
            self.assertEqual(self.check(MOM, it)[0], 400)
        self.assertEqual(self.owners(it)['done'], [])

    def test_not_once_the_sharers_access_ends(self):
        it = self.add(MOM, 'Water plants', share=[{'email': 'owner@example.com', 'check': True}])
        self.post(OWNER, {'action': 'share_from', 'from': MOM['sub'], 'choice': 'shown'})
        with mock.patch.dict(lf._users_table.items[0], {'tools': []}):
            lf._members.clear()
            self.assertEqual(self.check(OWNER, it, sharer=MOM)[0], 400)
        lf._members.clear()
        self.assertEqual(self.check(OWNER, it, sharer=MOM)[0], 200)

    def test_one_offs_close_once_and_undo_reopens(self):
        it = self.helped('Return jacket', recurrence={'type': 'once'})
        self.assertEqual(self.check(MOM, it)[0], 200)
        self.assertTrue(self.owners(it)['archived'])
        self.assertEqual(self.check(MOM, it)[0], 400)
        self.assertEqual(len(self.owners(it)['done']), 1)
        self.assertEqual(self.check(MOM, it, 'shared_undo')[0], 200)
        self.assertFalse(self.owners(it)['archived'])
        self.post(OWNER, {'action': 'obe', 'item_id': it['id']})
        self.assertEqual(self.check(MOM, it)[0], 400)

    def test_only_their_own_check_off_can_be_undone(self):
        it = self.helped()
        self.post(OWNER, {'action': 'done', 'item_id': it['id']})
        self.assertEqual(self.check(MOM, it, 'shared_undo')[0], 400)
        self.assertEqual(len(self.owners(it)['done']), 1)

    def test_the_owner_can_undo_it_and_edits_keep_who(self):
        it = self.helped()
        self.check(MOM, it)
        self.post(OWNER, {'action': 'save_item', 'item': {**it, 'name': 'Filter', 'done_by': {}}})
        mine = self.owners(it)
        self.assertEqual(mine['done_by'][mine['done'][0]]['name'], 'Mom')
        self.post(OWNER, {'action': 'undo_done', 'item_id': it['id'], 'at': mine['done'][0]})
        self.assertNotIn('done_by', self.owners(it))

    def test_others_it_is_shared_with_do_not_see_who(self):
        ann = {'email': 'ann@example.com', 'sub': '555', 'name': 'Ann', 'role': 'member', 'tools': ['checklist']}
        lf._users_table.items.append({'email': 'ann@example.com', 'name': 'Ann', 'tools': ['checklist']})
        self.post(ann, {'action': 'share_from', 'from': OWNER['sub'], 'choice': 'shown'})
        it = self.add(OWNER, 'Pool filter', share=[{'email': e, 'check': True, 'history': True, 'notes': True}
                                                   for e in ('mom@example.com', 'ann@example.com')])
        self.check(MOM, it)
        _, hers = self.get(ann)
        self.assertTrue(hers['shared_with_me'][0]['items'][0]['last_done'])
        self.assertNotIn('yours', hers['shared_with_me'][0]['items'][0])
        self.assertNotIn('mom', json.dumps(hers).lower())
        self.assertEqual(self.check(ann, it, 'shared_undo')[0], 400)

    def test_deleting_all_my_data_leaves_my_check_offs_on_their_list(self):
        it = self.helped()
        self.check(MOM, it)
        self.post(MOM, {'action': 'delete_all_data', 'confirm': 'delete'})
        self.assertEqual([b['name'] for b in self.owners(it)['done_by'].values()], ['Mom'])

    def test_a_check_off_racing_an_unshare_or_delete_loses(self):
        it = self.helped()
        # Un-shared just before the check-off is written: refused on the retry.
        self.during_put(1, lambda: self.post(OWNER, {'action': 'save_item', 'item': {**it, 'share': []}}))
        self.assertEqual(self.check(MOM, it)[0], 400)
        self.assertEqual(self.owners(it)['done'], [])
        # Deleted between the check-off and its copy: the copy doesn't come back.
        it = self.helped('Sheets')
        self.during_put(2, lambda: self.post(OWNER, {'action': 'delete_all_data', 'confirm': 'delete'}))
        self.check(MOM, it)
        self.assertNotIn(b'Sheets', b''.join(self.s3.objects.values()))

    def test_a_check_off_does_not_lose_the_owners_edit(self):
        it = self.helped()
        self.during_put(1, lambda: self.post(OWNER, {'action': 'save_item', 'item': {**it, 'name': 'Filter'}}))
        self.assertEqual(self.check(MOM, it)[0], 200)
        self.assertEqual((self.owners(it)['name'], len(self.owners(it)['done'])), ('Filter', 1))

    # ---- Sharing a whole space
    def space(self, name='Move', **extra):
        _, doc = self.post(OWNER, {'action': 'save_space', 'space': {'name': name, **extra}})
        return next(s for s in doc['spaces'] if s['name'] == name)

    def test_a_shared_space_covers_whatever_is_in_it(self):
        sp = self.space(share=[{'email': 'mom@example.com'}], description='private plans')
        other = self.space('Taxes')
        self.assertEqual(self.shared_with(MOM), [])
        self.add(OWNER, 'Pool filter')
        self.add(OWNER, 'Receipts', space=other['id'])
        it = self.add(OWNER, 'Book movers', space=sp['id'])          # added later
        self.post(OWNER, {'action': 'import_items', 'space_id': sp['id'], 'items': [{'code': 'A1', 'name': 'Imported'}]})
        self.assertEqual(self.shared_with(MOM), ['Book movers', 'Imported'])
        _, hers = self.get(MOM)
        copy = hers['shared_with_me'][0]['items'][0]
        self.assertEqual(copy['space'], {'id': sp['id'], 'name': 'Move'})
        for hidden in ('private plans', 'private note', 'Taxes', 'can_check'):
            self.assertNotIn(hidden, json.dumps(hers))
        self.post(OWNER, {'action': 'save_item', 'item': {**it, 'space': None}})     # moved out
        self.assertEqual(self.shared_with(MOM), ['Imported'])

    def test_a_space_stops_being_shared(self):
        sp = self.space(share=[{'email': 'mom@example.com'}])
        self.add(OWNER, 'Book movers', space=sp['id'])
        self.post(OWNER, {'action': 'save_space', 'space': {'id': sp['id'], 'name': 'Move!'}})   # an older page
        self.assertEqual(self.shared_with(MOM), ['Book movers'])
        self.post(OWNER, {'action': 'archive_space', 'space_id': sp['id'], 'archived': True})
        self.assertEqual(self.shared_with(MOM), [])
        self.post(OWNER, {'action': 'archive_space', 'space_id': sp['id'], 'archived': False})
        self.assertEqual(self.shared_with(MOM), ['Book movers'])
        self.post(OWNER, {'action': 'save_space', 'space': {'id': sp['id'], 'name': 'Move', 'share': []}})
        self.assertEqual(self.shared_with(MOM), [])

    def test_checking_off_through_a_space(self):
        sp = self.space(share=[{'email': 'mom@example.com', 'check': True}])
        it = self.add(OWNER, 'Book movers', space=sp['id'])
        self.assertEqual(self.check(MOM, it)[0], 200)
        self.assertEqual(len(self.owners(it)['done']), 1)
        self.post(OWNER, {'action': 'save_item', 'item': {**it, 'space': None}})
        self.assertEqual(self.check(MOM, it)[0], 400)

    def test_an_item_shared_both_ways_shows_once_with_both(self):
        sp = self.space(share=[{'email': 'mom@example.com', 'notes': True}])
        self.add(OWNER, 'Book movers', space=sp['id'], share=[{'email': 'mom@example.com', 'check': True}])
        [copy] = self.get(MOM)[1]['shared_with_me'][0]['items']
        self.assertEqual((copy['notes'], copy['can_check']), ('private note', True))
        # Shared on its own only: the space it's in isn't named.
        quiet = self.space('Surprise party')
        self.add(OWNER, 'Buy candles', space=quiet['id'], share=[{'email': 'mom@example.com'}])
        self.assertNotIn('Surprise party', json.dumps(self.get(MOM)[1]))

    def test_delete_all_clears_a_shared_space(self):
        sp = self.space(share=[{'email': 'mom@example.com'}])
        self.add(OWNER, 'Book movers', space=sp['id'])
        self.post(OWNER, {'action': 'delete_all_data', 'confirm': 'delete'})
        self.assertNotIn(b'Book movers', b''.join(self.s3.objects.values()))

    def test_a_clash_is_retried(self):
        it = self.add(OWNER, 'Pool filter')
        key = 'users/111/checklist.json'

        def other_device():
            doc = self.s3.doc(key)
            doc['items'][0]['done'].append('2026-12-01T00:00:00Z')
            self.s3.objects[key] = json.dumps(doc).encode()
        self.s3.race.append(other_device)
        status, doc = self.post(OWNER, {'action': 'done', 'item_id': it['id']})
        self.assertEqual(status, 200)
        self.assertEqual(len(doc['items'][0]['done']), 2)        # neither check-off lost

    def during_put(self, n, fn):
        """Run fn just before the nth put from now (another request landing in between)."""
        self.s3.race.append(fn if n == 1 else lambda: self.during_put(n - 1, fn))

    def test_a_slower_save_does_not_bring_back_an_unshared_item(self):
        it = self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com'}])
        # The check-off is saved (put 1); before its copy goes out (put 2),
        # another device un-shares the item.
        self.during_put(2, lambda: self.post(OWNER, {'action': 'save_item', 'item': {**it, 'share': []}}))
        self.assertEqual(self.post(OWNER, {'action': 'done', 'item_id': it['id']})[0], 200)
        self.assertEqual(self.s3.doc('users/111/checklist.json')['items'][0]['share'], [])
        self.assertEqual(self.shared_with(MOM), [])

    def test_a_slower_save_does_not_bring_back_a_deleted_list(self):
        it = self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com'}])
        self.during_put(2, lambda: self.post(OWNER, {'action': 'delete_all_data', 'confirm': 'delete'}))
        self.post(OWNER, {'action': 'done', 'item_id': it['id']})
        self.assertNotIn(b'Pool filter', b''.join(self.s3.objects.values()))

    def test_delete_clears_a_copy_put_back_while_it_ran(self):
        self.add(OWNER, 'Pool filter', share=[{'email': 'mom@example.com'}])
        key = lf.inbox_key('mom@example.com')
        old = self.s3.objects[key]
        # Copies cleared (put 1); a save already under way writes the old copy; list emptied (put 2).
        self.during_put(2, lambda: self.s3.objects.update({key: old}))
        self.post(OWNER, {'action': 'delete_all_data', 'confirm': 'delete'})
        self.assertNotIn(b'Pool filter', b''.join(self.s3.objects.values()))

    def test_one_off_due_date_saved_edited_and_shared(self):
        item = self.add(OWNER, 'Deactivate the old key', recurrence={'type': 'once', 'due': '2026-12-18'},
                        share=[{'email': 'mom@example.com'}])
        self.assertEqual(item['recurrence'], {'type': 'once', 'due': '2026-12-18', 'remind_days': 7})

        # Clearing the date makes it a plain one-off again.
        _, doc = self.post(OWNER, {'action': 'save_item', 'item': {**item, 'recurrence': {'type': 'once', 'due': ''}}})
        self.assertEqual(next(i for i in doc['items'] if i['id'] == item['id'])['recurrence'], {'type': 'once'})

        # A shared copy carries the due date, so the other person sees when it's due.
        self.post(OWNER, {'action': 'save_item', 'item': {**item, 'recurrence': {'type': 'once', 'due': '2027-01-04', 'remind_days': 2}}})
        _, mine = self.get(MOM)
        copy = mine['shared_with_me'][0]['items'][0]
        self.assertEqual(copy['recurrence'], {'type': 'once', 'due': '2027-01-04', 'remind_days': 2})

    def test_bad_one_off_due_date_is_a_400(self):
        status, body = self.post(OWNER, {'action': 'save_item', 'item': {'name': 'x', 'recurrence': {'type': 'once', 'due': 'soon'}}})
        self.assertEqual(status, 400)
        self.assertIn('YYYY-MM-DD', body['error'])

    def test_member_without_checklist_is_refused(self):
        self.assertFalse(lf.can_use(SAM, 'checklist'))
        self.assertTrue(lf.can_use(MOM, 'checklist'))


if __name__ == '__main__':
    unittest.main()
