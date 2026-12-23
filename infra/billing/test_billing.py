"""Billing flow (#232): python3 -m unittest test_billing.py

Stripe, DynamoDB and SES are faked; the webhook signature is real (signed
here with a test secret and checked by the stripe library).
"""
import copy
import hashlib
import hmac
import json
import os
import sys
import time
import unittest
from datetime import datetime, timezone
from unittest import mock
from urllib.parse import parse_qs, urlparse

import jwt

sys.path.insert(0, os.path.dirname(__file__))
os.environ.update({
    'TICKET_SECRET': 't' * 48, 'LINK_SECRET': 'l' * 48, 'STRIPE_WEBHOOK_SECRET': 'whsec_test',
    'API_URL': 'https://api.example.com', 'SITE_URL': 'https://setsunaya.com',
    'GOOGLE_CLIENT_ID': 'client', 'ALLOWED_EMAILS': 'owner@example.com', 'OWNER_NOTIFY': 'hello@setsunaya.com',
    'TOOLS': json.dumps({'checklist': {'name': 'Checklist', 'month': 'price_cm', 'year': 'price_cy',
                                       'month_cents': 100, 'year_cents': 1000},
                         'nutrition': {'name': 'Nutrition', 'month': 'price_nm', 'year': 'price_ny',
                                       'month_cents': 100, 'year_cents': 1000}}),
    'TIERS': json.dumps({'2': {'month': 'price_2m', 'year': 'price_2y', 'month_cents': 175, 'year_cents': 1750}}),
    'REASONS': json.dumps(['I want to try it for myself', 'Something else']),
})
import billing as b  # noqa: E402

DAY = 86400
NOW = 1_800_000_000

# ---------------------------------------------------------------- fakes


class FakeStore:
    def __init__(self):
        self.reqs, self.users, self.codes = {}, {}, {}

    def put_request(self, req):
        assert req['id'] not in self.reqs
        self.reqs[req['id']] = dict(copy.deepcopy(req), subs={}, checkout={})

    def get_request(self, rid):
        return copy.deepcopy(self.reqs.get(rid))

    def requests_for_email(self, email):
        return [copy.deepcopy(r) for r in self.reqs.values() if r['email'] == email]

    def list_requests(self):
        return [copy.deepcopy(r) for r in self.reqs.values()]

    def set_status(self, rid, new, expected, now, **fields):
        r = self.reqs.get(rid)
        if not r or r['status'] not in expected:
            return False
        r.update(fields, status=new, updated_at=now)
        return True

    def set_once(self, rid, field, value):
        r = self.reqs.get(rid)
        if not r or field in r:
            return False
        r[field] = value
        return True

    def replace_customer(self, rid, old, new):
        r = self.reqs.get(rid)
        if not r or r.get('customer') != old:
            return False
        r['customer'] = new
        return True

    def set_checkout(self, rid, key, session_id, gen, sel=''):
        self.reqs[rid]['checkout'][key] = {'id': session_id, 'gen': gen, 'sel': sel}

    def set_sub(self, rid, tool, sub_id, plan, state, now, since=None):
        cur = self.reqs[rid]['subs'].get(tool)
        if cur and cur['id'] == sub_id and cur['status'] == state:
            return False
        sub = {'id': sub_id, 'plan': plan, 'status': state}
        if since:
            sub['since'] = since
        if state != 'active':
            sub['until'] = now
        self.reqs[rid]['subs'][tool] = sub
        return True

    def set_sub_end(self, rid, tool, ends_at):
        sub = self.reqs[rid]['subs'][tool]
        if ends_at is None:
            sub.pop('ends_at', None)
        else:
            sub['ends_at'] = ends_at

    def grant_tool(self, email, name, tool, now):
        u = self.users.setdefault(email, {'tools': [], 'billed': set(), 'name': name})
        if tool not in u['tools']:
            u['tools'].append(tool)
            u['billed'].add(tool)

    def remove_tool(self, email, tool):
        u = self.users.get(email)
        if u and tool in u['billed']:
            u['billed'].discard(tool)
            if tool in u['tools']:
                u['tools'].remove(tool)


    def invite(self, email):
        u = self.users.get(email)
        return {'tools': list(u['tools']), 'disabled': bool(u.get('disabled'))} if u else None

    def list_people(self):
        return [{'email': e, 'name': u.get('name', ''), 'tools': list(u['tools']), 'billed': sorted(u['billed']),
                 'signed_in': bool(u.get('sub')), 'disabled': bool(u.get('disabled')), 'invited_at': '', 'last_used_at': 0}
                for e, u in self.users.items()]

    def tool_calls(self, tool):
        return {}

    def put_code(self, code):
        if code['id'] in self.codes:
            return False
        self.codes[code['id']] = dict(copy.deepcopy(code), uses=0, claims={}, status='on')
        return True

    def get_code(self, cid):
        return copy.deepcopy(self.codes.get(cid))

    def list_codes(self):
        return [copy.deepcopy(c) for c in self.codes.values()]

    def claim_code(self, cid, email, rid, now):
        c = self.codes.get(cid)
        if (not c or c['status'] != 'on' or c['uses'] >= c['max_uses'] or c['expires_at'] <= now
                or email in c['claims']):
            return False
        c['claims'][email] = rid
        c['uses'] += 1
        return True

    def set_code_status(self, cid, status):
        if cid not in self.codes:
            return False
        self.codes[cid]['status'] = status
        return True


class Obj(dict):
    def to_dict(self):
        return copy.deepcopy(dict(self))


class FakeStripe:
    """Just enough of StripeClient.v1 for the flows, with idempotency keys honoured."""

    def __init__(self):
        self.objects, self.by_key, self.calls, self.n, self.decline = {}, {}, [], 0, False
        v1 = mock.Mock()
        v1.customers.create = self._creator('cus', lambda p: dict(p))
        v1.checkout.sessions.create = self._creator('cs', self._session)
        v1.customers.retrieve = self._get
        v1.checkout.sessions.retrieve = self._get
        v1.checkout.sessions.expire = self._expire
        v1.subscriptions.retrieve = lambda i: Obj(self.objects[i])
        v1.subscriptions.cancel = self._cancel
        v1.invoice_payments.list = lambda params: Obj({'data': [p for p in self.objects.values()
                                                                 if p.get('object') == 'invoice_payment'
                                                                 and p['invoice'] == params['invoice']]})
        v1.invoices.list = lambda params: Obj({'data': [i for i in self.objects.values()
                                                         if i.get('object') == 'invoice'
                                                         and i['subscription'] == params['subscription']]})
        v1.invoices.create_preview = lambda params: Obj({'amount_due': 25})
        v1.subscriptions.update = self._update
        v1.refunds.create = self._creator('re', lambda p: dict(p))
        v1.billing_portal.sessions.create = lambda params: Obj({'url': 'https://billing.stripe.com/p/session'})
        self.v1 = v1

    def construct_event(self, payload, sig, secret):
        import stripe
        return stripe.StripeClient('sk_test_x').construct_event(payload, sig, secret)

    def _creator(self, prefix, build):
        def create(params, options=None):
            key = (options or {}).get('idempotency_key')
            self.calls.append((prefix, params, key))
            if key and key in self.by_key:
                return Obj(self.objects[self.by_key[key]])
            self.n += 1
            obj = dict(build(params), id=f'{prefix}_{self.n}')
            self.objects[obj['id']] = obj
            if key:
                self.by_key[key] = obj['id']
            return Obj(obj)
        return create

    def _get(self, i):
        if i not in self.objects:   # Stripe's "No such ..." (another mode, or deleted)
            import stripe
            raise stripe.InvalidRequestError(f'No such object: {i}', 'id', code='resource_missing', http_status=404)
        return Obj(self.objects[i])

    def _session(self, p):
        return dict(p, status='open', url=f'https://checkout.stripe.com/c/{self.n}', subscription=None)

    def _expire(self, i):
        self.objects[i]['status'] = 'expired'

    def _update(self, i, params=None, options=None):
        self.calls.append(('update', i, params))
        if self.decline:
            raise RuntimeError('card_declined')
        sub = self.objects[i]
        changes = params.get('items') or []
        keep = [it for it in sub['items']['data']
                if not any(x.get('id') == it['id'] and x.get('deleted') for x in changes)]
        first = sub['items']['data'][0]
        interval = first['price']['recurring']['interval']
        for x in changes:
            if 'price' in x:
                self.n += 1
                keep.append({'id': f'si_{self.n}', 'price': {'id': x['price'], 'recurring': {'interval': interval}},
                             'current_period_start': first['current_period_start'],
                             'current_period_end': first['current_period_end']})
        sub['items']['data'] = keep
        sub['metadata'].update(params.get('metadata') or {})
        if not changes or params.get('proration_behavior') == 'none':
            return Obj(sub)   # nothing charged now
        self.n += 1
        inv_id = f'in_{self.n}'
        self.objects[inv_id] = {'id': inv_id, 'object': 'invoice', 'subscription': i, 'created': time.time()}
        self.objects[f'inpay_{self.n}'] = {
            'id': f'inpay_{self.n}', 'object': 'invoice_payment', 'invoice': inv_id, 'amount_paid': 25,
            'payment': {'type': 'payment_intent', 'payment_intent': f'pi_{self.n}'}}
        return Obj(sub)

    def _cancel(self, i, params=None):
        self.calls.append(('cancel', i, params))
        self.objects[i]['status'] = 'canceled'

    def pay(self, session_id, interval='month', amount=100, start=NOW):
        """The customer pays a checkout page: a subscription and its paid invoice appear."""
        s = self.objects[session_id]
        self.n += 1
        sub_id, inv_id = f'sub_{self.n}', f'in_{self.n}'
        self.objects[sub_id] = {
            'id': sub_id, 'object': 'subscription', 'status': 'active', 'customer': s['customer'],
            'metadata': dict(s['subscription_data']['metadata']), 'latest_invoice': inv_id,
            'items': {'data': [{'id': f'si_{self.n}_{k}', 'price': {'id': li['price'], 'recurring': {'interval': interval}},
                                'current_period_start': start,
                                'current_period_end': start + (365 if interval == 'year' else 30) * DAY}
                               for k, li in enumerate(s['line_items'])]}}
        self.objects[inv_id] = {'id': inv_id, 'object': 'invoice', 'subscription': sub_id, 'created': start}
        self.objects[f'inpay_{self.n}'] = {
            'id': f'inpay_{self.n}', 'object': 'invoice_payment', 'invoice': inv_id, 'amount_paid': amount,
            'payment': {'type': 'payment_intent', 'payment_intent': f'pi_{self.n}'}}
        s.update(status='complete', subscription=sub_id)
        return sub_id


class FakeMailer:
    def __init__(self):
        self.sent = []

    def send(self, to, subject, text):
        self.sent.append((to, subject, text))

    def subjects(self, to=None):
        return [s for t, s, _ in self.sent if to is None or t == to]

# ---------------------------------------------------------------- helpers


def http(method, path, body=None, params=None, headers=None, raw=None):
    return {'requestContext': {'http': {'method': method}}, 'rawPath': path, 'queryStringParameters': params,
            'headers': headers or {}, 'body': raw if raw is not None else (json.dumps(body) if body is not None else '')}


def signed(event_type, obj, secret='whsec_test', livemode=False):
    payload = json.dumps({'id': 'evt_1', 'object': 'event', 'type': event_type, 'livemode': livemode,
                          'api_version': '2026-12-16.endive', 'data': {'object': obj}})
    t = int(time.time())
    sig = hmac.new(secret.encode(), f'{t}.{payload}'.encode(), hashlib.sha256).hexdigest()
    return http('POST', '/stripe/webhook', raw=payload, headers={'stripe-signature': f't={t},v1={sig}'})


def query(url):
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


class BillingTest(unittest.TestCase):
    def setUp(self):
        self.db, self.sc, self.mail = FakeStore(), FakeStripe(), FakeMailer()
        mock.patch.object(b, 'store', self.db).start()
        mock.patch.object(b, 'mailer', self.mail).start()
        mock.patch.object(b, '_stripe', self.sc).start()
        self.clock = mock.patch('time.time', return_value=NOW).start()
        self.addCleanup(mock.patch.stopall)

    def at(self, t):
        self.clock.return_value = t

    def ask(self, email='sam@example.com', tools=('checklist',), **over):
        ticket = b.make_ticket(int(time.time()) - 10)
        body = dict({'name': 'Sam Lee', 'email': email, 'tools': list(tools), 'reason': 'I want to try it for myself',
                     'note': 'hi', 'ticket': ticket, 'website': ''}, **over)
        return b.lambda_handler(http('POST', '/request', body), None)

    def only_request(self):
        (rid,) = self.db.reqs
        return rid

    def owner(self, action, ids):
        with mock.patch.object(b, 'authenticate_owner', return_value=None):
            return json.loads(b.lambda_handler(http('POST', '/requests', {'action': action, 'ids': ids}), None)['body'])

    def approved(self, **kw):
        self.ask(**kw)
        rid = self.only_request()
        self.owner('approve', [rid])
        return rid

    def offer(self, rid, k=None):
        res = b.lambda_handler(http('GET', '/offer', params={'r': rid, 'k': k or b.sign('offer', rid)}), None)
        return res['statusCode'], json.loads(res['body'])

    def checkout(self, rid, picks=('checklist',), plan='month', k=None):
        res = b.lambda_handler(http('POST', '/checkout', {'r': rid, 'k': k or b.sign('offer', rid),
                                                          'plan': plan, 'picks': list(picks)}), None)
        return res['statusCode'], json.loads(res['body'])

    def click(self, rid, picks=('checklist',), plan='month'):
        status, body = self.checkout(rid, picks, plan)
        self.assertEqual(status, 200, body)
        return body['url']

    def session(self, rid):
        return self.db.reqs[rid]['checkout']['current']['id']

    def paid(self, picks=('checklist',), plan='month', **kw):
        rid = self.approved(**kw)
        url = self.click(rid, picks, plan)
        session = self.session(rid)
        sub = self.sc.pay(session)
        res = b.lambda_handler(signed('checkout.session.completed', {'id': session, 'object': 'checkout.session'}), None)
        self.assertEqual(res['statusCode'], 200)
        return rid, sub, url

    # ------------------------------------------------------------ the form

    def test_form_get_gives_tools_reasons_and_ticket(self):
        data = json.loads(b.lambda_handler(http('GET', '/request'), None)['body'])
        self.assertEqual([t['id'] for t in data['tools']], ['checklist', 'nutrition'])
        self.assertTrue(data['reasons'] and data['ticket'])

    def test_request_is_saved_pending_with_got_it_and_owner_note(self):
        self.assertEqual(self.ask(tools=['nutrition', 'checklist', 'energy'])['statusCode'], 200)
        req = self.db.reqs[self.only_request()]
        self.assertEqual((req['status'], req['tools']), ('pending', ['checklist', 'nutrition']))
        self.assertEqual(self.mail.subjects(), ['Got your request', 'New tool request'])

    def test_form_refusals(self):
        self.assertEqual(self.ask(ticket=b.make_ticket(NOW))['statusCode'], 400)        # too fast
        self.assertEqual(self.ask(email='nope')['statusCode'], 400)
        self.assertEqual(self.ask(tools=['energy'])['statusCode'], 400)
        self.assertEqual(self.ask(reason='made up')['statusCode'], 400)
        self.assertEqual(self.ask(website='spam')['statusCode'], 200)                    # honeypot
        self.assertEqual(self.db.reqs, {})

    def test_a_closed_tool_is_greyed_out_and_refused_but_kept_by_its_people(self):
        rid, sub, _ = self.paid(['nutrition'], 'month', tools=['nutrition'])   # has it before it closes
        with mock.patch.object(b, 'CLOSED_TOOLS', {'nutrition'}):
            data = json.loads(b.lambda_handler(http('GET', '/request'), None)['body'])
            self.assertEqual({t['id']: t['closed'] for t in data['tools']}, {'checklist': False, 'nutrition': True})
            res = self.ask(email='new@example.com', tools=['checklist', 'nutrition'])
            self.assertEqual(res['statusCode'], 400)
            self.assertIn("Nutrition isn't taking new people", json.loads(res['body'])['error'])
            self.assertEqual(self.ask(email='new@example.com', tools=['checklist'])['statusCode'], 200)
            self.assertEqual(self.db.reqs[rid]['subs']['nutrition']['status'], 'active')
            self.assertIn('nutrition', self.db.users[self.db.reqs[rid]['email']]['tools'])

    def test_repeat_and_denied_requests_look_fine_but_change_nothing(self):
        self.ask()
        self.ask()   # still pending
        self.assertEqual(len(self.db.reqs), 1)
        self.owner('deny', [self.only_request()])
        self.assertEqual(self.ask(tools=['nutrition'])['statusCode'], 200)
        self.assertEqual(len(self.db.reqs), 1)
        self.assertIn('About your request', self.mail.subjects())

    def test_allow_again_lets_a_denied_person_ask_again_without_inviting_them(self):
        self.ask()
        rid = self.only_request()
        self.assertEqual(self.owner('allow', [rid])['done'], [])          # only for denied or revoked
        self.owner('deny', [rid])
        sent = len(self.mail.sent)
        self.assertEqual(self.owner('allow', [rid])['done'], [rid])
        self.assertEqual(len(self.mail.sent), sent)                        # nothing emailed
        self.assertEqual(self.db.reqs[rid]['status'], 'denied')            # history kept
        self.assertEqual(b.public_request(self.db.reqs[rid])['allowed_again_at'], NOW)
        self.at(NOW + 60)
        self.assertEqual(self.ask()['statusCode'], 200)
        new = [r for r in self.db.reqs.values() if r['id'] != rid]
        self.assertEqual([r['status'] for r in new], ['pending'])           # waits for approval

    # ------------------------------------------------------------ approve and pay

    def test_approve_emails_one_link_to_the_join_page(self):
        rid = self.approved()
        req = self.db.reqs[rid]
        self.assertEqual((req['status'], req['expires_at']), ('approved', NOW + 7 * DAY))
        text = self.mail.sent[-1][2]
        self.assertIn(b.join_link(rid), text)
        self.assertIn('/join?r=', text)
        self.assertEqual(self.owner('approve', [rid]), {'done': [], 'skipped': [rid]})   # only once

    def test_offer_lists_approved_tools_and_tiers(self):
        rid = self.approved()
        status, body = self.offer(rid)
        self.assertEqual((status, body['state'], body['name']), (200, 'open', 'Sam'))
        self.assertEqual([t['id'] for t in body['tools']], ['checklist'])
        self.assertEqual(body['tools'][0]['price'], {'month': 100, 'year': 1000})
        self.assertEqual(body['tiers'], [{'count': 2, 'price': {'month': 175, 'year': 1750}}])
        self.assertEqual(body['manage_url'], b.manage_link(rid))   # "Manage my plan" after paying
        self.assertEqual(self.offer(rid, k='x' * 43)[0], 404)

    def test_checkout_makes_one_page_and_reuses_it(self):
        rid = self.approved(tools=('checklist', 'nutrition'))
        url = self.click(rid, ('checklist', 'nutrition'))
        self.assertTrue(url.startswith('https://checkout.stripe.com/'))
        self.assertEqual(self.click(rid, ('nutrition', 'checklist')), url)   # same picks, same page
        (_, cus_params, cus_key), (_, params, key) = self.sc.calls
        self.assertEqual((cus_params['email'], cus_key), ('sam@example.com', f'customer-{rid}'))
        self.assertEqual(params['mode'], 'subscription')
        self.assertEqual(params['line_items'], [{'price': 'price_2m', 'quantity': 1}])   # the two-tool price
        self.assertEqual(params['client_reference_id'], rid)
        self.assertEqual(params['subscription_data']['metadata'],
                         {'request_id': rid, 'tools': f'checklist@{rid},nutrition@{rid}', 'plan': 'month'})
        self.assertEqual(key, f'checkout-{rid}-1')

    def test_one_tool_or_a_count_with_no_tier_is_priced_per_tool(self):
        rid = self.approved(tools=('checklist', 'nutrition'))
        self.click(rid, ('checklist',), plan='year')
        self.assertEqual(self.sc.calls[-1][1]['line_items'], [{'price': 'price_cy', 'quantity': 1}])
        with mock.patch.object(b, 'TIERS', {}):
            self.click(rid, ('checklist', 'nutrition'), plan='year')
        self.assertEqual(self.sc.calls[-1][1]['line_items'],
                         [{'price': 'price_cy', 'quantity': 1}, {'price': 'price_ny', 'quantity': 1}])

    def test_changing_picks_closes_the_other_page(self):
        rid = self.approved(tools=('checklist', 'nutrition'))
        self.click(rid, ('checklist',), plan='month')
        first = self.session(rid)
        self.click(rid, ('checklist',), plan='year')
        self.assertEqual(self.sc.objects[first]['status'], 'expired')
        self.assertEqual(self.db.reqs[rid]['checkout']['current']['gen'], 2)

    def test_bad_picks_and_stale_links_are_refused(self):
        rid = self.approved()
        self.assertEqual(self.checkout(rid, k='x' * 43)[0], 400)
        self.assertEqual(self.checkout(rid, ('nutrition',))[0], 400)   # not approved for it
        self.assertEqual(self.checkout(rid, ())[0], 400)
        self.assertEqual(self.checkout(rid, plan='week')[0], 400)
        self.at(NOW + 8 * DAY)
        self.assertEqual(self.checkout(rid)[0], 409)
        self.assertEqual(self.offer(rid)[1]['state'], 'expired')
        self.assertEqual(self.sc.calls, [])

    # ------------------------------------------------------------ webhook

    def test_payment_opens_the_tool_once(self):
        rid, sub, _ = self.paid()
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist'])
        self.assertEqual(self.db.reqs[rid]['status'], 'active')
        self.assertEqual(self.db.reqs[rid]['subs']['checklist'], {'id': sub, 'plan': 'month', 'status': 'active', 'since': NOW})
        # Duplicate and later events change nothing and send no second welcome.
        for kind in ('checkout.session.completed', 'customer.subscription.created', 'customer.subscription.updated'):
            obj = {'id': sub, 'object': 'subscription'} if kind.startswith('customer') else \
                {'id': self.session(rid), 'object': 'checkout.session'}
            b.lambda_handler(signed(kind, obj), None)
        self.assertEqual(self.mail.subjects('sam@example.com').count('Checklist is open'), 1)
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist'])
        self.assertIn(b.portal_link(rid), self.mail.sent[-1][2])
        self.assertEqual(self.offer(rid)[1]['state'], 'paid')
        self.assertEqual(self.checkout(rid)[0], 409)   # can't pay for it again

    def test_one_payment_opens_several_tools_and_cancel_ends_them(self):
        rid, sub, _ = self.paid(picks=('checklist', 'nutrition'), tools=('checklist', 'nutrition'))
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist', 'nutrition'])
        self.assertEqual(self.mail.subjects('sam@example.com').count('Checklist and Nutrition are open'), 1)
        self.sc.objects[sub]['status'] = 'canceled'
        b.lambda_handler(signed('customer.subscription.deleted', {'id': sub}), None)
        self.assertEqual(self.db.users['sam@example.com']['tools'], [])
        self.assertEqual(self.db.reqs[rid]['status'], 'ended')

    def test_revoke_refunds_a_shared_subscription_once(self):
        rid, sub, _ = self.paid(picks=('checklist', 'nutrition'), tools=('checklist', 'nutrition'))
        self.owner('revoke', [rid])
        self.assertEqual(len([k for k, *_ in self.sc.calls if k == 're']), 1)
        self.assertEqual(self.db.users['sam@example.com']['tools'], [])

    def test_bad_signature_or_other_mode_is_refused(self):
        rid = self.approved()
        self.click(rid)
        session = self.session(rid)
        self.sc.pay(session)
        self.assertEqual(b.lambda_handler(signed('checkout.session.completed', {'id': session}, secret='whsec_other'),
                                          None)['statusCode'], 400)
        b.lambda_handler(signed('checkout.session.completed', {'id': session}, livemode=True), None)
        self.assertNotIn('sam@example.com', self.db.users)

    def test_event_payload_is_not_trusted(self):
        """A subscription event is re-read from Stripe: what it claims doesn't matter."""
        rid, sub, _ = self.paid()
        b.lambda_handler(signed('customer.subscription.deleted', {'id': sub, 'status': 'canceled'}), None)
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist'])   # Stripe still says active

    def test_late_event_after_cancel_doesnt_reopen(self):
        rid, sub, _ = self.paid()
        self.sc.objects[sub]['status'] = 'canceled'
        b.lambda_handler(signed('customer.subscription.deleted', {'id': sub}), None)
        b.lambda_handler(signed('customer.subscription.updated', {'id': sub}), None)   # older event, arriving late
        self.assertEqual(self.db.users['sam@example.com']['tools'], [])
        self.assertEqual(self.db.reqs[rid]['status'], 'ended')

    def test_cancelling_keeps_free_access_given_by_hand(self):
        self.db.users['sam@example.com'] = {'tools': ['checklist', 'talks'], 'billed': set(), 'name': 'Sam'}
        rid, sub, _ = self.paid()
        self.assertEqual(self.db.users['sam@example.com']['billed'], set())   # it was already theirs
        self.sc.objects[sub]['status'] = 'canceled'
        b.lambda_handler(signed('customer.subscription.deleted', {'id': sub}), None)
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist', 'talks'])

    def test_owners_invite_is_never_changed(self):
        self.paid(email='owner@example.com')
        self.assertNotIn('owner@example.com', self.db.users)

    def test_paying_twice_for_one_tool_is_refunded(self):
        rid, first, _ = self.paid()
        # A second checkout page for the same tool (say, opened before the first was paid).
        s = self.sc.v1.checkout.sessions.create(params=dict(self.sc.objects[self.session(rid)]))
        second = self.sc.pay(s['id'], amount=100)
        b.lambda_handler(signed('customer.subscription.created', {'id': second}), None)
        self.assertEqual(self.sc.objects[second]['status'], 'canceled')
        refunds = [p for k, p, _ in self.sc.calls if k == 're']
        self.assertEqual(refunds[-1]['amount'], 100)
        self.assertEqual(self.db.reqs[rid]['subs']['checklist']['id'], first)

    # ------------------------------------------------------------ adding a tool later

    def second_request(self, tool='nutrition'):
        self.assertEqual(self.ask(tools=(tool,))['statusCode'], 200)
        rid2 = [r for r in self.db.reqs if self.db.reqs[r]['tools'] == [tool]][0]
        self.owner('approve', [rid2])
        return rid2

    def test_adding_a_tool_moves_the_plan_to_the_tier_price(self):
        rid, sub, _ = self.paid()
        rid2 = self.second_request()
        _, offer = self.offer(rid2)
        self.assertEqual([t['id'] for t in offer['current']['month']['tools']], ['checklist'])
        status, body = self.checkout(rid2, ('nutrition',))
        self.assertEqual(body['upgrade'], {'plan': 'month', 'now_cents': 25, 'then_cents': 175,
                                           'tools': ['Checklist', 'Nutrition']})
        self.assertNotIn('update', [c[0] for c in self.sc.calls])   # nothing charged yet
        res = b.lambda_handler(http('POST', '/checkout', {'r': rid2, 'k': b.sign('offer', rid2), 'plan': 'month',
                                                          'picks': ['nutrition'], 'confirm': True}), None)
        self.assertEqual(json.loads(res['body']), {'added': True})
        (_, sid, params) = [c for c in self.sc.calls if c[0] == 'update'][0]
        self.assertEqual(sid, sub)
        self.assertEqual(params['proration_behavior'], 'always_invoice')
        self.assertEqual(params['payment_behavior'], 'error_if_incomplete')
        self.assertEqual([x['price'] for x in params['items'] if 'price' in x], ['price_2m'])
        self.assertEqual(len([x for x in params['items'] if x.get('deleted')]), 1)
        self.assertEqual(params['metadata']['tools'], f'checklist@{rid},nutrition@{rid2}')
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist', 'nutrition'])
        self.assertEqual(self.db.reqs[rid2]['status'], 'active')
        self.assertEqual(self.db.reqs[rid2]['customer'], self.db.reqs[rid]['customer'])
        self.assertIn('Nutrition is open', self.mail.subjects('sam@example.com'))
        # Cancelling ends both, across both requests.
        self.sc.objects[sub]['status'] = 'canceled'
        b.lambda_handler(signed('customer.subscription.deleted', {'id': sub}), None)
        self.assertEqual(self.db.users['sam@example.com']['tools'], [])
        self.assertEqual((self.db.reqs[rid]['status'], self.db.reqs[rid2]['status']), ('ended', 'ended'))

    def test_a_declined_card_or_another_plan_gets_its_own_checkout(self):
        rid, sub, _ = self.paid()
        rid2 = self.second_request()
        self.assertIn('url', self.checkout(rid2, ('nutrition',), plan='year')[1])   # yearly can't join monthly
        self.sc.decline = True
        res = b.lambda_handler(http('POST', '/checkout', {'r': rid2, 'k': b.sign('offer', rid2), 'plan': 'month',
                                                          'picks': ['nutrition'], 'confirm': True}), None)
        self.assertIn('url', json.loads(res['body']))
        self.assertEqual(self.sc.objects[sub]['metadata']['tools'], f'checklist@{rid}')
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist'])

    # ------------------------------------------------------------ managing a plan

    def manage(self, rid, body=None):
        k = b.sign('manage', rid)
        if body is None:
            res = b.lambda_handler(http('GET', '/plan', params={'r': rid, 'k': k}), None)
        else:
            res = b.lambda_handler(http('POST', '/plan', dict(body, r=rid, k=k)), None)
        return res['statusCode'], json.loads(res['body'])

    def test_welcome_email_links_the_manage_page(self):
        rid, _, _ = self.paid()
        self.assertIn(b.manage_link(rid), self.mail.sent[-1][2])
        self.assertEqual(self.manage(rid + 'x')[0], 404)
        res = b.lambda_handler(http('GET', '/plan', params={'r': rid, 'k': b.sign('offer', rid)}), None)
        self.assertEqual(res['statusCode'], 404)

    def test_welcome_email_links_each_tool_that_opened(self):
        self.paid()
        text = self.mail.sent[-1][2]
        self.assertIn('open now:\nhttps://setsunaya.com/checklist\n', text)
        self.assertNotIn('https://setsunaya.com/nutrition', text)

    def test_welcome_email_names_each_link_when_several_open(self):
        self.paid(picks=('checklist', 'nutrition'), tools=('checklist', 'nutrition'))
        self.assertIn('Checklist: https://setsunaya.com/checklist\nNutrition: https://setsunaya.com/nutrition\n',
                      self.mail.sent[-1][2])

    def test_drop_keeps_the_tool_until_renewal_then_bills_less(self):
        rid, sub, _ = self.paid(picks=('checklist', 'nutrition'), tools=('checklist', 'nutrition'))
        status, view = self.manage(rid)
        self.assertEqual(status, 200)
        (plan,) = view['plans']
        self.assertEqual(([t['id'] for t in plan['tools']], plan['cents'], plan['renews_at']),
                         (['checklist', 'nutrition'], 175, NOW + 30 * DAY))
        status, view = self.manage(rid, {'action': 'drop', 'plan': sub, 'tool': 'nutrition'})
        self.assertEqual(status, 200, view)
        (plan,) = view['plans']
        self.assertEqual(([t['id'] for t in plan['tools']], [t['id'] for t in plan['dropping']], plan['cents']),
                         (['checklist'], ['nutrition'], 100))
        update = [c for c in self.sc.calls if c[0] == 'update'][-1][2]
        self.assertEqual(update['proration_behavior'], 'none')
        self.assertEqual([it['price']['id'] for it in self.sc.objects[sub]['items']['data']], ['price_cm'])
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist', 'nutrition'])   # still open
        self.assertEqual(self.db.reqs[rid]['subs']['nutrition']['ends_at'], NOW + 30 * DAY)
        b.sweep(NOW + DAY)                                                  # not yet
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist', 'nutrition'])
        self.assertEqual(self.manage(rid, {'action': 'drop', 'plan': sub, 'tool': 'checklist'})[0], 409)   # the only one left
        b.sweep(NOW + 30 * DAY)                                             # renewed
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist'])
        self.assertEqual(self.db.reqs[rid]['subs']['nutrition']['status'], 'ended')
        self.assertEqual(self.db.reqs[rid]['status'], 'active')
        self.assertEqual(self.sc.objects[sub]['metadata']['dropping'], '')
        self.assertFalse([c for c in self.sc.calls if c[0] == 're'])        # nothing refunded

    def test_undo_puts_a_dropped_tool_back(self):
        rid, sub, _ = self.paid(picks=('checklist', 'nutrition'), tools=('checklist', 'nutrition'))
        self.manage(rid, {'action': 'drop', 'plan': sub, 'tool': 'nutrition'})
        status, view = self.manage(rid, {'action': 'undo', 'plan': sub, 'tool': 'nutrition'})
        self.assertEqual(status, 200, view)
        self.assertEqual((sorted(t['id'] for t in view['plans'][0]['tools']), view['plans'][0]['dropping']),
                         (['checklist', 'nutrition'], []))
        self.assertEqual([it['price']['id'] for it in self.sc.objects[sub]['items']['data']], ['price_2m'])
        self.assertNotIn('ends_at', self.db.reqs[rid]['subs']['nutrition'])
        b.sweep(NOW + 31 * DAY)
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist', 'nutrition'])

    def test_revoking_while_a_tool_is_dropped_closes_both(self):
        rid, sub, _ = self.paid(picks=('checklist', 'nutrition'), tools=('checklist', 'nutrition'))
        self.manage(rid, {'action': 'drop', 'plan': sub, 'tool': 'nutrition'})
        self.owner('revoke', [rid])
        self.assertEqual(self.db.users['sam@example.com']['tools'], [])

    def test_swap_changes_a_tool_for_an_approved_one_at_no_cost(self):
        rid, sub, _ = self.paid()
        self.at(NOW + DAY)
        self.ask(tools=('nutrition',))
        rid2 = next(r for r in self.db.reqs if r != rid)
        self.owner('approve', [rid2])
        status, view = self.manage(rid)
        self.assertEqual([t['id'] for t in view['swaps']], ['nutrition'])
        self.assertEqual(view['adds'], [{'id': 'nutrition', 'name': b.tool_name('nutrition'), 'url': b.join_link(rid2)}])
        status, view = self.manage(rid, {'action': 'swap', 'plan': sub, 'tool': 'checklist', 'to': 'nutrition'})
        self.assertEqual(status, 200, view)
        self.assertEqual(([t['id'] for t in view['plans'][0]['tools']], view['swaps']), (['nutrition'], []))
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['nutrition'])
        self.assertEqual((self.db.reqs[rid]['status'], self.db.reqs[rid2]['status']), ('ended', 'active'))
        self.assertEqual([it['price']['id'] for it in self.sc.objects[sub]['items']['data']], ['price_nm'])
        self.assertEqual(self.sc.objects[sub]['metadata']['tools'], f'nutrition@{rid2}')
        self.assertIn('Nutrition is open', self.mail.subjects())
        self.assertFalse([c for c in self.sc.calls if c[0] == 're'])
        # The swap can't be repeated, and a tool nobody approved can't be swapped in.
        self.assertEqual(self.manage(rid, {'action': 'swap', 'plan': sub, 'tool': 'nutrition', 'to': 'checklist'})[0], 409)

    def test_someone_else_cant_change_a_plan(self):
        rid, sub, _ = self.paid()
        self.ask(email='alex@example.com', tools=('nutrition',))
        rid2 = next(r for r in self.db.reqs if r != rid)
        self.owner('approve', [rid2])
        self.assertEqual(self.manage(rid2, {'action': 'drop', 'plan': sub, 'tool': 'checklist'})[0], 409)
        self.assertEqual(self.manage(rid2)[1]['plans'], [])

    def test_owner_page_gets_each_tools_period(self):
        rid, sub, _ = self.paid()
        self.at(NOW + 5 * DAY)
        b.lambda_handler(signed('customer.subscription.updated', {'id': sub}), None)   # e.g. a renewal
        got = b.public_request(self.db.reqs[rid])['subs']['checklist']
        self.assertEqual((got['status'], got['since']), ('active', NOW))                 # start kept
        self.assertNotIn('until', got)
        self.at(NOW + 40 * DAY)
        self.sc.objects[sub]['status'] = 'canceled'
        b.lambda_handler(signed('customer.subscription.deleted', {'id': sub}), None)
        got = b.public_request(self.db.reqs[rid])['subs']['checklist']
        self.assertEqual((got['status'], got['since'], got['until']), ('ended', NOW, NOW + 40 * DAY))

    def test_my_plan_gives_a_payer_their_manage_link_and_others_none(self):
        def ask(email, token):
            with mock.patch.object(b, 'verify_google_token', return_value={'email': email, 'exp': NOW + 60}):
                return b.lambda_handler(http('GET', '/my-plan', headers={'authorization': 'Bearer ' + token}), None)
        res = ask('sam@example.com', 'a')
        self.assertEqual((res['statusCode'], json.loads(res['body'])['url']), (200, None))   # asked, not paid
        rid, _, _ = self.paid()
        url = json.loads(ask('sam@example.com', 'b')['body'])['url']
        self.assertEqual(url, b.manage_link(rid))
        self.assertIsNone(json.loads(ask('someone@example.com', 'c')['body'])['url'])
        self.assertEqual(b.lambda_handler(http('GET', '/my-plan'), None)['statusCode'], 401)

    def test_paying_separately_gives_a_second_subscription(self):
        rid, sub, _ = self.paid()
        rid2 = self.second_request()
        res = b.lambda_handler(http('POST', '/checkout', {'r': rid2, 'k': b.sign('offer', rid2), 'plan': 'month',
                                                          'picks': ['nutrition'], 'separate': True}), None)
        self.assertIn('url', json.loads(res['body']))
        self.assertNotIn('update', [c[0] for c in self.sc.calls])   # the first plan is left alone
        page = self.sc.objects[self.session(rid2)]
        self.assertEqual(page['customer'], self.db.reqs[rid]['customer'])
        self.assertEqual([li['price'] for li in page['line_items']], ['price_nm'])   # one tool, its own price
        sub2 = self.sc.pay(self.session(rid2))
        b.lambda_handler(signed('checkout.session.completed', {'id': self.session(rid2), 'object': 'checkout.session'}), None)
        self.assertNotEqual(sub2, sub)
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist', 'nutrition'])
        self.assertEqual(self.sc.objects[sub]['metadata']['tools'], f'checklist@{rid}')
        # Cancelling one plan leaves the other tool open.
        self.sc.objects[sub]['status'] = 'canceled'
        b.lambda_handler(signed('customer.subscription.deleted', {'id': sub}), None)
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['nutrition'])
        # Revoking the second request refunds only its own payment.
        self.owner('revoke', [rid2])
        self.assertEqual([p['amount'] for k, p, _ in self.sc.calls if k == 're'], [100])
        self.assertEqual(self.db.users['sam@example.com']['tools'], [])

    def test_revoke_after_adding_refunds_both_payments(self):
        rid, sub, _ = self.paid()
        rid2 = self.second_request()
        b.lambda_handler(http('POST', '/checkout', {'r': rid2, 'k': b.sign('offer', rid2), 'plan': 'month',
                                                    'picks': ['nutrition'], 'confirm': True}), None)
        self.owner('revoke', [rid])
        self.assertEqual(sorted(p['amount'] for k, p, _ in self.sc.calls if k == 're'), [25, 100])
        b.lambda_handler(signed('customer.subscription.deleted', {'id': sub}), None)
        self.assertEqual(self.db.users['sam@example.com']['tools'], [])

    def test_yearly_refund_for_a_tool_added_mid_year(self):
        m = 365.25 / 12 * DAY
        # Added after 6 months (paid for 6), revoked after 8: 4 of those 6 come back.
        self.assertEqual(b.refund_amount(600, 'year', NOW, NOW + 8.5 * m, NOW + 6.2 * m), 400)

    # ------------------------------------------------------------ revoke

    def test_revoke_monthly_refunds_the_month_and_removes_the_tool(self):
        rid, sub, _ = self.paid()
        self.at(NOW + 20 * DAY)
        self.assertEqual(self.owner('revoke', [rid]), {'done': [rid], 'skipped': []})
        refund = [(p, k) for kind, p, k in self.sc.calls if kind == 're'][0]
        self.assertEqual(refund[0]['amount'], 100)
        self.assertEqual(refund[0]['payment_intent'].split('_')[0], 'pi')
        self.assertTrue(refund[1].startswith(f'refund-{sub}-in_'))
        self.assertEqual(self.sc.objects[sub]['status'], 'canceled')
        self.assertEqual(self.db.users['sam@example.com']['tools'], [])
        self.assertEqual((self.db.reqs[rid]['status'], self.db.reqs[rid]['refunded']), ('revoked', 100))
        self.assertEqual(self.mail.subjects()[-1], 'Your access has ended')
        # The cancellation's own webhook afterwards changes nothing.
        b.lambda_handler(signed('customer.subscription.deleted', {'id': sub}), None)
        self.assertEqual(self.db.reqs[rid]['subs']['checklist']['status'], 'revoked')

    def test_paying_after_revoke_is_refunded(self):
        rid, sub, _ = self.paid()
        self.owner('revoke', [rid])
        self.sc.objects[sub]['status'] = 'active'   # say a stale page got paid
        b.lambda_handler(signed('customer.subscription.updated', {'id': sub}), None)
        self.assertEqual(self.db.users['sam@example.com']['tools'], [])

    def test_refund_amounts(self):
        m = 365.25 / 12 * DAY
        self.assertEqual(b.refund_amount(100, 'month', NOW, NOW + 25 * DAY), 100)
        self.assertEqual(b.refund_amount(1000, 'year', NOW, NOW + DAY), 1000)        # first month: all of it
        self.assertEqual(b.refund_amount(1000, 'year', NOW, NOW + 3.5 * m), 750)     # 3 finished months used
        self.assertEqual(b.refund_amount(1000, 'year', NOW, NOW + 11.9 * m), 83)     # rounded down
        self.assertEqual(b.refund_amount(1000, 'year', NOW, NOW + 13 * m), 0)

    # ------------------------------------------------------------ sweep

    def test_one_reminder_then_expiry(self):
        rid = self.approved()
        self.click(rid)
        session = self.session(rid)
        before = len(self.mail.sent)
        for day in (1, 4, 5, 6):
            self.at(NOW + day * DAY)
            b.lambda_handler({'sweep': True}, None)
        self.assertEqual(self.mail.subjects()[before:], ['Your invite is still open'])
        self.at(NOW + 7 * DAY)
        self.assertEqual(b.lambda_handler({'sweep': True}, None), {'reminded': 0, 'expired': 1})
        self.assertEqual(self.db.reqs[rid]['status'], 'expired')
        self.assertEqual(self.sc.objects[session]['status'], 'expired')
        # Expired can ask again; it's a new request.
        self.assertEqual(self.ask()['statusCode'], 200)
        self.assertEqual(len(self.db.reqs), 2)

    # ------------------------------------------------------------ invite links and group codes

    def codes(self, body=None):
        with mock.patch.object(b, 'authenticate_owner', return_value=None):
            res = b.lambda_handler(http('POST' if body else 'GET', '/codes', body), None)
        return res['statusCode'], json.loads(res['body'])

    def make(self, kind='link', tool='checklist', label='Patrick', **kw):
        status, body = self.codes(dict({'action': 'create', 'kind': kind, 'tool': tool, 'label': label}, **kw))
        self.assertEqual(status, 200, body)
        return body['code']

    def use(self, code, email='pat@example.com', plan='month', name='Pat Doe'):
        ident = {'email': email, 'name': name, 'sub': 'g-' + email, 'exp': NOW + 3600, 'iat': NOW}
        with mock.patch.object(b, 'signed_in', return_value=(ident, None)):
            res = b.lambda_handler(http('POST', '/invite', {'c': code, 'plan': plan}), None)
        return res['statusCode'], json.loads(res['body'])

    def look(self, code):
        res = b.lambda_handler(http('GET', '/invite', params={'c': code}), None)
        return res['statusCode'], json.loads(res['body'])

    def pay_invite(self, email='pat@example.com'):
        (rid,) = [r['id'] for r in self.db.reqs.values() if r['email'] == email and r['status'] == 'approved']
        session = self.session(rid)
        sub = self.sc.pay(session)
        b.lambda_handler(signed('checkout.session.completed', {'id': session, 'object': 'checkout.session'}), None)
        return rid, sub

    def test_a_personal_link_goes_straight_to_payment_for_one_person(self):
        code = self.make(label='Patrick from WFG')
        self.assertEqual((code['kind'], code['max_uses'], code['expires_at']), ('link', 1, NOW + 30 * DAY))
        self.assertEqual(code['url'], f"https://setsunaya.com/invite?c={code['id']}")
        self.assertEqual(self.look(code['id']), (200, {'state': 'open', 'kind': 'link', 'tool': {
            'id': 'checklist', 'name': 'Checklist', 'price': {'month': 100, 'year': 1000}}}))   # no label shown
        status, body = self.use(code['id'], plan='year')
        self.assertEqual(status, 200, body)
        self.assertTrue(body['url'].startswith('https://checkout.stripe.com/'))
        (req,) = self.db.reqs.values()
        self.assertEqual((req['status'], req['tools'], req['name'], req['via'], req['note'], req['expires_at']),
                         ('approved', ['checklist'], 'Pat Doe', code['id'], 'Patrick from WFG', NOW + 7 * DAY))
        self.assertEqual(self.sc.calls[-1][1]['line_items'], [{'price': 'price_cy', 'quantity': 1}])
        self.assertEqual(self.mail.subjects(), ['Invite used'])   # the owner hears; no approval step
        # Tapping it again: the same page, no second place used.
        self.assertEqual(self.use(code['id'], plan='year')[1]['url'], body['url'])
        self.assertEqual(self.db.codes[code['id']]['uses'], 1)
        # Anyone else: used up.
        self.assertEqual(self.use(code['id'], email='other@example.com'), (409, {
            'state': 'used', 'error': self.use(code['id'], email='other@example.com')[1]['error']}))
        self.assertEqual(self.look(code['id'])[1]['state'], 'used')
        # Paying opens it like any approved request.
        rid, sub = self.pay_invite()
        self.assertEqual(self.db.users['pat@example.com']['tools'], ['checklist'])
        self.assertEqual(self.db.reqs[rid]['status'], 'active')
        self.assertIn('Checklist is open', self.mail.subjects('pat@example.com'))
        self.assertEqual(self.use(code['id']), (200, {'state': 'have', 'tool': 'checklist'}))

    def test_a_group_code_takes_a_set_number_of_people_until_its_last_day(self):
        code = self.make('group', label='Spirit Team', uses=2, until=NOW + 10 * DAY, code='spirit-team')
        self.assertEqual(code['id'], 'SPIRIT-TEAM')
        self.assertEqual(self.use('spirit-team', email='a@example.com')[0], 200)   # typed in any case
        self.assertEqual(self.use('SPIRIT-TEAM', email='b@example.com')[0], 200)
        status, body = self.use('SPIRIT-TEAM', email='c@example.com')
        self.assertEqual((status, body['state']), (409, 'full'))
        reqs = sorted(self.db.reqs.values(), key=lambda r: r['email'])
        self.assertEqual([(r['email'], r['reason']) for r in reqs],
                         [('a@example.com', 'Group code'), ('b@example.com', 'Group code')])   # one subscription each
        self.assertEqual(len({r['customer'] for r in reqs}), 2)
        status, listed = self.codes()
        self.assertEqual([c['email'] for c in listed['codes'][0]['claims']], ['a@example.com', 'b@example.com'])
        # Last day, and turning it off and on.
        other = self.make('group', label='Dinner', uses=5, until=NOW + DAY)
        self.codes({'action': 'off', 'id': other['id']})
        self.assertEqual(self.use(other['id'])[1]['state'], 'off')
        self.codes({'action': 'on', 'id': other['id']})
        self.at(NOW + DAY)
        self.assertEqual(self.use(other['id'])[1]['state'], 'ended')

    def test_codes_are_checked_when_made(self):
        bad = [{'kind': 'other'}, {'tool': 'energy'}, {'label': ' '},
               {'kind': 'group', 'uses': 0, 'until': NOW + DAY}, {'kind': 'group', 'uses': 501, 'until': NOW + DAY},
               {'kind': 'group', 'uses': 5, 'until': NOW}, {'kind': 'group', 'uses': 5, 'until': NOW + 400 * DAY},
               {'kind': 'group', 'uses': 5, 'until': NOW + DAY, 'code': 'abc'}]
        for over in bad:
            body = dict({'action': 'create', 'kind': 'link', 'tool': 'checklist', 'label': 'X'}, **over)
            self.assertEqual(self.codes(body)[0], 400, over)
        self.make('group', uses=5, until=NOW + DAY, code='TAKEN1')
        self.assertEqual(self.codes({'action': 'create', 'kind': 'group', 'tool': 'checklist', 'label': 'X',
                                     'uses': 5, 'until': NOW + DAY, 'code': 'taken1'})[0], 409)
        self.assertEqual(self.look('nope'), (404, {'state': 'invalid'}))
        self.assertEqual(self.use('NOSUCHCODE')[1]['state'], 'invalid')
        self.assertEqual(self.db.reqs, {})

    def test_codes_page_needs_an_owner(self):
        self.assertEqual(b.lambda_handler(http('GET', '/codes'), None)['statusCode'], 401)
        with mock.patch.object(b, 'verify_google_token', return_value={'email': 'who@example.com', 'exp': NOW + 60}):
            res = b.lambda_handler(http('POST', '/codes', {'action': 'create', 'kind': 'link', 'tool': 'checklist',
                                                           'label': 'me'}, headers={'authorization': 'Bearer x'}), None)
        self.assertEqual(res['statusCode'], 403)
        self.assertEqual(self.db.codes, {})
        self.assertEqual(self.use('x' * 22, email='pat@example.com')[1]['state'], 'invalid')
        res = b.lambda_handler(http('POST', '/invite', {'c': 'x' * 22}), None)
        self.assertEqual(res['statusCode'], 401)   # using one needs Google sign-in

    def test_closed_tools_take_no_new_codes_and_stop_group_codes(self):
        link = self.make()
        group = self.make('group', uses=5, until=NOW + DAY)
        with mock.patch.object(b, 'CLOSED_TOOLS', {'checklist'}):
            self.assertEqual(self.codes({'action': 'create', 'kind': 'link', 'tool': 'checklist', 'label': 'X'})[0], 400)
            self.assertEqual(self.use(group['id'], email='a@example.com')[1]['state'], 'closed')
            self.assertEqual(self.use(link['id'])[0], 200)   # made before closing: like an approved request

    def test_someone_who_has_the_tool_or_was_turned_away_uses_no_place(self):
        code = self.make('group', uses=5, until=NOW + DAY)
        self.db.users['free@example.com'] = {'tools': ['checklist'], 'billed': set()}
        self.assertEqual(self.use(code['id'], email='free@example.com'), (200, {'state': 'have', 'tool': 'checklist'}))
        self.assertEqual(self.use(code['id'], email='owner@example.com')[1]['state'], 'have')
        self.db.users['off@example.com'] = {'tools': [], 'billed': set(), 'disabled': True}
        self.assertEqual(self.use(code['id'], email='off@example.com')[0], 403)
        self.ask(email='no@example.com')
        self.owner('deny', [self.only_request()])
        self.assertEqual(self.use(code['id'], email='no@example.com')[1]['state'], 'blocked')
        self.assertEqual(self.db.codes[code['id']]['uses'], 0)

    def test_an_approved_request_is_used_before_a_place_on_the_code(self):
        rid = self.approved(email='pat@example.com')
        code = self.make('group', uses=5, until=NOW + DAY)
        status, body = self.use(code['id'])
        self.assertEqual(status, 200)
        self.assertEqual(self.db.reqs[rid]['checkout']['current']['id'], self.session(rid))
        self.assertEqual((len(self.db.reqs), self.db.codes[code['id']]['uses']), (1, 0))

    def test_a_lapsed_try_opens_again_while_the_code_works(self):
        code = self.make()
        self.use(code['id'])
        (rid,) = self.db.reqs
        self.at(NOW + 8 * DAY)
        b.lambda_handler({'sweep': True}, None)
        self.assertEqual(self.db.reqs[rid]['status'], 'expired')
        status, body = self.use(code['id'])
        self.assertEqual(status, 200, body)
        self.assertEqual((self.db.reqs[rid]['status'], self.db.reqs[rid]['expires_at']), ('approved', NOW + 15 * DAY))
        self.assertEqual(len(self.db.reqs), 1)
        self.codes({'action': 'off', 'id': code['id']})
        self.at(NOW + 23 * DAY)
        b.lambda_handler({'sweep': True}, None)
        self.assertEqual(self.use(code['id'])[1]['state'], 'ended')

    def test_a_code_for_someone_already_paying_goes_to_join_to_see_the_new_price(self):
        self.paid(email='pat@example.com')
        code = self.make(tool='nutrition')
        status, body = self.use(code['id'])
        rid = next(r['id'] for r in self.db.reqs.values() if r.get('via') == code['id'])
        self.assertEqual((status, body), (200, {'url': b.join_link(rid)}))
        self.assertEqual(self.offer(rid)[1]['current']['month']['tools'][0]['id'], 'checklist')
        # On the other billing period there's nothing to join: straight to Stripe.
        self.assertTrue(self.use(code['id'], plan='year')[1]['url'].startswith('https://checkout.stripe.com/'))

    def test_a_customer_or_page_left_from_test_mode_is_replaced(self):
        """Requests made in the sandbox keep test-mode IDs that live Stripe refuses."""
        self.ask(email='pat@example.com')
        old = self.only_request()
        self.db.reqs[old].update(customer='cus_fromtestmode', status='expired',
                                 checkout={'current': {'id': 'cs_fromtestmode', 'gen': 1, 'sel': 'x'}})
        code = self.make(tool='nutrition')
        status, body = self.use(code['id'])
        self.assertEqual(status, 200, body)
        new = next(r for r in self.db.reqs.values() if r['id'] != old)
        self.assertNotEqual(new['customer'], 'cus_fromtestmode')
        self.assertIn(new['customer'], self.sc.objects)
        # A request that already stored the old customer gets a new one too.
        self.db.reqs[old].update(status='approved', expires_at=NOW + DAY)
        self.assertEqual(self.checkout(old, ('checklist',))[0], 200)
        self.assertIn(self.db.reqs[old]['customer'], self.sc.objects)
        self.assertEqual(self.db.reqs[old]['checkout']['current']['gen'], 2)

    # ------------------------------------------------------------ keys and sign-in

    def test_key_from_the_wrong_mode_is_refused(self):
        ssm = mock.Mock(**{'get_parameter.return_value': {'Parameter': {'Value': 'sk_live_abc'}}})
        with mock.patch.object(b, '_stripe', None), mock.patch('boto3.client', return_value=ssm):
            with self.assertRaises(RuntimeError):
                b.stripe_client()

    def test_requests_page_needs_an_owner(self):
        res = b.lambda_handler(http('GET', '/requests'), None)
        self.assertEqual(res['statusCode'], 401)
        with mock.patch.object(b, 'verify_google_token', return_value={'email': 'who@example.com', 'exp': NOW + 60}):
            res = b.lambda_handler(http('GET', '/requests', headers={'authorization': 'Bearer x'}), None)
        self.assertEqual(res['statusCode'], 403)
        with mock.patch.object(b, 'verify_google_token', return_value={'email': 'owner@example.com', 'exp': NOW + 60}):
            res = b.lambda_handler(http('GET', '/requests', headers={'authorization': 'Bearer y'}), None)
        self.assertEqual(res['statusCode'], 200)

    def people(self):
        with mock.patch.object(b, 'authenticate_owner', return_value=None):
            res = b.lambda_handler(http('GET', '/requests'), None)
        self.assertEqual(res['statusCode'], 200)
        return json.loads(res['body'])['people']

    def test_people_lists_owners_payers_and_those_added_by_hand(self):
        self.paid()
        self.db.users['mom@example.com'] = {'tools': ['nutrition'], 'billed': set(), 'name': 'Mom', 'sub': 'g-1'}
        got = {p['email']: p for p in self.people()}
        self.assertEqual(set(got), {'owner@example.com', 'sam@example.com', 'mom@example.com'})
        self.assertTrue(got['owner@example.com']['owner'])
        self.assertEqual((got['mom@example.com']['tools'], got['mom@example.com']['billed']), (['nutrition'], []))
        self.assertTrue(got['mom@example.com']['signed_in'])
        self.assertEqual(got['sam@example.com']['billed'], ['checklist'])
        self.assertNotIn('g-1', json.dumps(got))   # the Google account ID stays on the server

    def test_usage_per_tool(self):
        now = 1799625600   # January 11, 2027
        calls = {'nutrition': {'last_call_at': now - 60, 'counted_from': now - 20 * 86400, 'calls': 30, 'calls_2026_12': 18, 'calls_2027_01': 12},
                 'energy': {'last_call_at': now, 'counted_from': now - 60, 'calls': 3, 'calls_2027_01': 3}}
        with mock.patch.object(self.db, 'tool_calls', side_effect=lambda t: calls.get(t, {})):
            got = {u['id']: u for u in b.tool_usage(self.db, now)}
        self.assertEqual(got['nutrition'], {'id': 'nutrition', 'name': 'Nutrition', 'last_call_at': now - 60, 'since': now - 20 * 86400,
                                            'per_day': 1.5, 'this_month': 12, 'last_month': 18})
        self.assertEqual(got['energy']['per_day'], 3)   # counted for a minute: not divided by a sliver of a day
        self.assertEqual((got['talks']['last_call_at'], got['talks']['per_day'], got['talks']['this_month']), (None, 0, 0))
        with mock.patch.object(self.db, 'tool_calls', side_effect=RuntimeError('no')):
            self.assertIsNone(b.tool_usage(self.db, now))

    def test_people_come_most_recent_first_after_owners(self):
        def person(e, last):
            return {'email': e, 'name': '', 'tools': [], 'billed': [], 'signed_in': False, 'disabled': False, 'invited_at': '', 'last_used_at': last}
        with mock.patch.object(self.db, 'list_people', return_value=[person('owner@example.com', 7), person('a@x.com', 0), person('b@x.com', 5), person('c@x.com', 9)]):
            got = self.people()
        self.assertEqual([p['email'] for p in got], ['owner@example.com', 'c@x.com', 'b@x.com', 'a@x.com'])
        self.assertEqual((got[0]['last_used_at'], got[0]['signed_in']), (7, None))

    def test_an_owner_on_the_invite_table_is_listed_once(self):
        self.db.users['owner@example.com'] = {'tools': ['checklist'], 'billed': set(), 'name': 'Me'}
        self.assertEqual([(p['email'], p['owner']) for p in self.people()], [('owner@example.com', True)])

    def test_people_unreadable_is_said_not_shown_as_empty(self):
        with mock.patch.object(self.db, 'list_people', side_effect=RuntimeError('no')):
            self.assertIsNone(self.people())

    def test_list_people_reads_every_page_of_the_table(self):
        store = object.__new__(b.DynamoStore)
        store.db = mock.Mock(**{'scan.side_effect': [
            {'Items': [{'email': {'S': 'a@example.com'}, 'name': {'S': 'A'}, 'tools': {'L': [{'S': 'checklist'}]},
                        'billed': {'SS': ['checklist']}, 'sub': {'S': 'g-2'}, 'invited_at': {'S': '2026-12-01T00:00:00+00:00'},
                        'last_used_at': {'N': '99'}},
                       {'email': {'S': 'tool:nutrition'}, 'calls': {'N': '3'}}],
             'LastEvaluatedKey': {'email': {'S': 'a@example.com'}}},
            {'Items': [{'email': {'S': 'b@example.com'}, 'disabled': {'BOOL': True}}]}]})
        a, z = store.list_people()
        self.assertEqual((a['tools'], a['billed'], a['signed_in'], a['disabled']), (['checklist'], ['checklist'], True, False))
        self.assertEqual((a['last_used_at'], z['last_used_at']), (99, 0))   # and the tool's counts aren't a person
        self.assertEqual((z['email'], z['name'], z['tools'], z['signed_in'], z['disabled']), ('b@example.com', '', [], False, True))

    def test_owner_gets_the_tools_session_here_and_my_plan_takes_one(self):
        secret = 's' * 48
        # PyJWT checks expiry against the real clock, so use it here.
        self.clock.return_value = now = int(datetime.now(timezone.utc).timestamp())
        with mock.patch.object(b, 'session_secret', return_value=secret):
            google = {'email': 'owner@example.com', 'sub': 'o-1', 'name': 'Owner', 'exp': now + 3600, 'iat': now}
            with mock.patch.object(b, 'verify_google_token', return_value=google):
                res = b.lambda_handler(http('GET', '/requests', headers={'authorization': 'Bearer g'}), None)
            self.assertEqual(res['statusCode'], 200)
            tok = res['headers'][b.SESSION_HEADER]
            with mock.patch.object(b, 'verify_google_token', side_effect=AssertionError('Google token checked')):
                res = b.lambda_handler(http('GET', '/requests', headers={'authorization': 'Bearer ' + tok}), None)
                self.assertEqual(res['statusCode'], 200)
                self.assertNotIn(b.SESSION_HEADER, res['headers'])   # renewed at most once a day
                # Someone else's session: the owner page stays closed, /my-plan answers.
                c = {'iss': b.SESSION_ISSUER, 'aud': b.SESSION_AUDIENCE, 'sub': 's-1', 'email': 'sam@example.com',
                     'iat': now, 'exp': now + 3600, 'auth_time': now}
                sam = jwt.encode(c, secret, algorithm='HS256')
                res = b.lambda_handler(http('GET', '/requests', headers={'authorization': 'Bearer ' + sam}), None)
                self.assertEqual(res['statusCode'], 403)
                res = b.lambda_handler(http('GET', '/my-plan', headers={'authorization': 'Bearer ' + sam}), None)
                self.assertNotEqual(res['statusCode'], 401)
                self.assertNotIn(b.SESSION_HEADER, res.get('headers', {}))
                forged = jwt.encode(c, 'x' * 48, algorithm='HS256')
                res = b.lambda_handler(http('GET', '/my-plan', headers={'authorization': 'Bearer ' + forged}), None)
                self.assertEqual(res['statusCode'], 401)


if __name__ == '__main__':
    unittest.main()
