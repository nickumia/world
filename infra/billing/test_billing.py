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
from unittest import mock
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(__file__))
os.environ.update({
    'TICKET_SECRET': 't' * 48, 'LINK_SECRET': 'l' * 48, 'STRIPE_WEBHOOK_SECRET': 'whsec_test',
    'API_URL': 'https://api.example.com', 'SITE_URL': 'https://setsunaya.com',
    'GOOGLE_CLIENT_ID': 'client', 'ALLOWED_EMAILS': 'owner@example.com', 'OWNER_NOTIFY': 'hello@setsunaya.com',
    'TOOLS': json.dumps({'checklist': {'name': 'Checklist', 'month': 'price_cm', 'year': 'price_cy'},
                         'nutrition': {'name': 'Nutrition', 'month': 'price_nm', 'year': 'price_ny'}}),
    'REASONS': json.dumps(['I want to try it for myself', 'Something else']),
})
import billing as b  # noqa: E402

DAY = 86400
NOW = 1_800_000_000

# ---------------------------------------------------------------- fakes


class FakeStore:
    def __init__(self):
        self.reqs, self.users = {}, {}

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

    def set_checkout(self, rid, key, session_id, gen):
        self.reqs[rid]['checkout'][key] = {'id': session_id, 'gen': gen}

    def set_sub(self, rid, tool, sub_id, plan, state, now):
        cur = self.reqs[rid]['subs'].get(tool)
        if cur and cur['id'] == sub_id and cur['status'] == state:
            return False
        self.reqs[rid]['subs'][tool] = {'id': sub_id, 'plan': plan, 'status': state}
        return True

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


class Obj(dict):
    def to_dict(self):
        return copy.deepcopy(dict(self))


class FakeStripe:
    """Just enough of StripeClient.v1 for the flows, with idempotency keys honoured."""

    def __init__(self):
        self.objects, self.by_key, self.calls, self.n = {}, {}, [], 0
        v1 = mock.Mock()
        v1.customers.create = self._creator('cus', lambda p: dict(p))
        v1.checkout.sessions.create = self._creator('cs', self._session)
        v1.checkout.sessions.retrieve = lambda i: Obj(self.objects[i])
        v1.checkout.sessions.expire = self._expire
        v1.subscriptions.retrieve = lambda i: Obj(self.objects[i])
        v1.subscriptions.cancel = self._cancel
        v1.invoice_payments.list = lambda params: Obj({'data': [p for p in self.objects.values()
                                                                 if p.get('object') == 'invoice_payment'
                                                                 and p['invoice'] == params['invoice']]})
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

    def _session(self, p):
        return dict(p, status='open', url=f'https://checkout.stripe.com/c/{self.n}', subscription=None)

    def _expire(self, i):
        self.objects[i]['status'] = 'expired'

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
            'items': {'data': [{'price': {'recurring': {'interval': interval}}, 'current_period_start': start}]}}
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

    def click(self, rid, tool='checklist', plan='month'):
        res = b.lambda_handler(http('GET', '/pay', params={'r': rid, 't': tool, 'p': plan,
                                                           'k': b.sign('pay', rid, tool, plan)}), None)
        self.assertEqual(res['statusCode'], 303)
        return res['headers']['Location']

    def paid(self, **kw):
        rid = self.approved(**kw)
        url = self.click(rid)
        session = self.db.reqs[rid]['checkout']['checklist:month']['id']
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

    def test_repeat_and_denied_requests_look_fine_but_change_nothing(self):
        self.ask()
        self.ask()   # still pending
        self.assertEqual(len(self.db.reqs), 1)
        self.owner('deny', [self.only_request()])
        self.assertEqual(self.ask(tools=['nutrition'])['statusCode'], 200)
        self.assertEqual(len(self.db.reqs), 1)
        self.assertIn('About your request', self.mail.subjects())

    # ------------------------------------------------------------ approve and pay

    def test_approve_emails_signed_links_for_each_plan(self):
        rid = self.approved()
        req = self.db.reqs[rid]
        self.assertEqual((req['status'], req['expires_at']), ('approved', NOW + 7 * DAY))
        text = self.mail.sent[-1][2]
        self.assertIn(b.pay_link(rid, 'checklist', 'month'), text)
        self.assertIn(b.pay_link(rid, 'checklist', 'year'), text)
        self.assertEqual(self.owner('approve', [rid]), {'done': [], 'skipped': [rid]})   # only once

    def test_pay_link_makes_one_checkout_page_and_reuses_it(self):
        rid = self.approved()
        url = self.click(rid)
        self.assertTrue(url.startswith('https://checkout.stripe.com/'))
        self.assertEqual(self.click(rid), url)
        (_, cus_params, cus_key), (_, params, key) = self.sc.calls
        self.assertEqual((cus_params['email'], cus_key), ('sam@example.com', f'customer-{rid}'))
        self.assertEqual(params['mode'], 'subscription')
        self.assertEqual(params['line_items'], [{'price': 'price_cm', 'quantity': 1}])
        self.assertEqual(params['client_reference_id'], rid)
        self.assertEqual(params['subscription_data']['metadata'], {'request_id': rid, 'tool': 'checklist', 'plan': 'month'})
        self.assertEqual(key, f'checkout-{rid}-checklist-month-1')

    def test_switching_plans_closes_the_other_page(self):
        rid = self.approved()
        self.click(rid, plan='month')
        first = self.db.reqs[rid]['checkout']['checklist:month']['id']
        self.click(rid, plan='year')
        self.assertEqual(self.sc.objects[first]['status'], 'expired')
        self.click(rid, plan='month')   # a new page, not the closed one
        self.assertEqual(self.db.reqs[rid]['checkout']['checklist:month']['gen'], 2)

    def test_bad_or_stale_links_go_back_to_the_site(self):
        rid = self.approved()
        bad = b.lambda_handler(http('GET', '/pay', params={'r': rid, 't': 'checklist', 'p': 'month', 'k': 'x' * 32}), None)
        self.assertTrue(bad['headers']['Location'].endswith('state=invalid'))
        self.at(NOW + 8 * DAY)
        self.assertTrue(self.click(rid).endswith('state=expired'))
        self.assertEqual(self.sc.calls, [])

    # ------------------------------------------------------------ webhook

    def test_payment_opens_the_tool_once(self):
        rid, sub, _ = self.paid()
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist'])
        self.assertEqual(self.db.reqs[rid]['status'], 'active')
        self.assertEqual(self.db.reqs[rid]['subs']['checklist'], {'id': sub, 'plan': 'month', 'status': 'active'})
        # Duplicate and later events change nothing and send no second welcome.
        for kind in ('checkout.session.completed', 'customer.subscription.created', 'customer.subscription.updated'):
            obj = {'id': sub, 'object': 'subscription'} if kind.startswith('customer') else \
                {'id': self.db.reqs[rid]['checkout']['checklist:month']['id'], 'object': 'checkout.session'}
            b.lambda_handler(signed(kind, obj), None)
        self.assertEqual(self.mail.subjects('sam@example.com').count('Checklist is open'), 1)
        self.assertEqual(self.db.users['sam@example.com']['tools'], ['checklist'])
        self.assertIn(b.portal_link(rid), self.mail.sent[-1][2])

    def test_bad_signature_or_other_mode_is_refused(self):
        rid = self.approved()
        self.click(rid)
        session = self.db.reqs[rid]['checkout']['checklist:month']['id']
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
        s = self.sc.v1.checkout.sessions.create(params=dict(self.sc.objects[self.db.reqs[rid]['checkout']['checklist:month']['id']]))
        second = self.sc.pay(s['id'], amount=100)
        b.lambda_handler(signed('customer.subscription.created', {'id': second}), None)
        self.assertEqual(self.sc.objects[second]['status'], 'canceled')
        refunds = [p for k, p, _ in self.sc.calls if k == 're']
        self.assertEqual(refunds[-1]['amount'], 100)
        self.assertEqual(self.db.reqs[rid]['subs']['checklist']['id'], first)

    # ------------------------------------------------------------ revoke

    def test_revoke_monthly_refunds_the_month_and_removes_the_tool(self):
        rid, sub, _ = self.paid()
        self.at(NOW + 20 * DAY)
        self.assertEqual(self.owner('revoke', [rid]), {'done': [rid], 'skipped': []})
        refund = [(p, k) for kind, p, k in self.sc.calls if kind == 're'][0]
        self.assertEqual(refund[0]['amount'], 100)
        self.assertEqual(refund[0]['payment_intent'].split('_')[0], 'pi')
        self.assertEqual(refund[1], f'refund-{sub}')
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
        session = self.db.reqs[rid]['checkout']['checklist:month']['id']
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


if __name__ == '__main__':
    unittest.main()
