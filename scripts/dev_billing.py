"""Local billing for scripts/dev-api.py: infra/billing/billing.py against
your Stripe sandbox, with no AWS.

Off unless STRIPE_SANDBOX_KEY is set to a sandbox (test-mode) secret or
restricted key: sk_test_... or rk_test_... A live key is refused. Then:
  - requests live in .dev-data/billing-requests.json, and paid tools are
    written to .dev-data/members.json (the local invite table), so
    `npm run dev:local -- --as you@example.com` opens them;
  - emails are printed to the dev-api console, links included;
  - prices are made in the sandbox from .dev-data/billing-config.json, by
    lookup keys that start with dev_, so they're made once and reused;
  - instead of webhooks, a loop re-reads open checkouts and subscriptions
    from Stripe every few seconds (no Stripe CLI needed);
  - invite links and group codes live in .dev-data/billing-codes.json;
  - you're signed in as the owner (owner@local) on /requests.
Steps are in infra/billing/README.md, "Run it locally".
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PREFIX = '/billing'
SYNC_SECONDS = 8

DEFAULT_CONFIG = {
    # Same tools and prices as infra/billing/variables.tf. Add tier prices
    # (US cents, keyed by tool count) to try "any two" and "all three":
    #   "tiers": {"2": {"month_cents": ..., "year_cents": ...}}
    'tools': {'checklist': 'Checklist', 'nutrition': 'Nutrition', 'talks': 'Looseleaf'},
    'month_cents': 100,
    'year_cents': 1000,
    'tiers': {},
    # Closed to new invites, as closed_tools in variables.tf.
    'closed': ['nutrition'],
}


class Store:
    """billing.DynamoStore, kept in JSON files. Same answers, no AWS."""

    def __init__(self, data):
        self.path = data / 'billing-requests.json'
        self.codes = data / 'billing-codes.json'
        self.members = data / 'members.json'
        self.lock = threading.RLock()

    def _load(self):
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def _save(self, reqs):
        self.path.write_text(json.dumps(reqs, indent=1))

    def put_request(self, req):
        with self.lock:
            reqs = self._load()
            reqs[req['id']] = dict(req, subs={}, checkout={})
            self._save(reqs)

    def get_request(self, rid):
        return self._load().get(rid)

    def requests_for_email(self, email):
        return [r for r in self._load().values() if r['email'] == email]

    def list_requests(self):
        return list(self._load().values())

    def set_status(self, rid, new, expected, now, **fields):
        with self.lock:
            reqs = self._load()
            r = reqs.get(rid)
            if not r or r['status'] not in expected:
                return False
            r.update(fields, status=new, updated_at=now)
            self._save(reqs)
            return True

    def set_once(self, rid, field, value):
        with self.lock:
            reqs = self._load()
            r = reqs.get(rid)
            if not r or field in r:
                return False
            r[field] = value
            self._save(reqs)
            return True

    def replace_customer(self, rid, old, new):
        with self.lock:
            reqs = self._load()
            r = reqs.get(rid)
            if not r or r.get('customer') != old:
                return False
            r['customer'] = new
            self._save(reqs)
            return True

    def set_checkout(self, rid, key, session_id, gen, sel=''):
        with self.lock:
            reqs = self._load()
            reqs[rid]['checkout'][key] = {'id': session_id, 'gen': gen, 'sel': sel}
            self._save(reqs)

    def set_sub(self, rid, tool, sub_id, plan, state, now, since=None):
        with self.lock:
            reqs = self._load()
            cur = reqs[rid]['subs'].get(tool)
            if cur and cur['id'] == sub_id and cur['status'] == state:
                return False
            sub = {'id': sub_id, 'plan': plan, 'status': state}
            if since:
                sub['since'] = since
            if state != 'active':
                sub['until'] = now
            reqs[rid]['subs'][tool] = sub
            reqs[rid]['updated_at'] = now
            self._save(reqs)
            return True

    def set_sub_end(self, rid, tool, ends_at):
        with self.lock:
            reqs = self._load()
            sub = reqs[rid]['subs'][tool]
            if ends_at is None:
                sub.pop('ends_at', None)
            else:
                sub['ends_at'] = ends_at
            self._save(reqs)

    # The invite table, as scripts/dev-api.py reads it: a list of items.

    def _people(self):
        return json.loads(self.members.read_text()) if self.members.exists() else []

    def grant_tool(self, email, name, tool, now):
        with self.lock:
            people = self._people()
            p = next((x for x in people if x['email'].lower() == email), None)
            if p is None:
                p = {'email': email, 'name': name, 'role': 'member', 'tools': []}
                people.append(p)
            if tool in p.setdefault('tools', []):
                return   # already theirs (paid, or free by hand)
            p['tools'].append(tool)
            p['billed'] = sorted(set(p.get('billed', [])) | {tool})
            self.members.write_text(json.dumps(people, indent=1))

    def remove_tool(self, email, tool):
        with self.lock:
            people = self._people()
            p = next((x for x in people if x['email'].lower() == email), None)
            if not p or tool not in p.get('billed', []):
                return   # free access, or not there: not ours to take away
            p['billed'] = [t for t in p['billed'] if t != tool]
            p['tools'] = [t for t in p.get('tools', []) if t != tool]
            self.members.write_text(json.dumps(people, indent=1))

    def tool_calls(self, tool):
        return {}   # not counted locally

    def list_people(self):
        return [{'email': m['email'], 'name': m.get('name', ''), 'tools': list(m.get('tools', [])),
                 'billed': sorted(m.get('billed', [])), 'signed_in': bool(m.get('sub')),
                 'disabled': bool(m.get('disabled')), 'invited_at': m.get('invited_at', ''), 'last_used_at': m.get('last_used_at', 0)} for m in self._people()]

    def invite(self, email):
        p = next((x for x in self._people() if x['email'].lower() == email), None)
        return {'tools': list(p.get('tools') or []), 'disabled': bool(p.get('disabled'))} if p else None

    # Invite links and group codes, in .dev-data/billing-codes.json.

    def _codes(self):
        return json.loads(self.codes.read_text()) if self.codes.exists() else {}

    def put_code(self, code):
        with self.lock:
            codes = self._codes()
            if code['id'] in codes:
                return False
            codes[code['id']] = dict(code, uses=0, claims={}, status='on')
            self.codes.write_text(json.dumps(codes, indent=1))
            return True

    def get_code(self, cid):
        return self._codes().get(cid)

    def list_codes(self):
        return list(self._codes().values())

    def claim_code(self, cid, email, rid, now):
        with self.lock:
            codes = self._codes()
            c = codes.get(cid)
            if (not c or c['status'] != 'on' or c['uses'] >= c['max_uses'] or c['expires_at'] <= now
                    or email in c['claims']):
                return False
            c['claims'][email] = rid
            c['uses'] += 1
            self.codes.write_text(json.dumps(codes, indent=1))
            return True

    def set_code_status(self, cid, status):
        with self.lock:
            codes = self._codes()
            if cid not in codes:
                return False
            codes[cid]['status'] = status
            self.codes.write_text(json.dumps(codes, indent=1))
            return True


class ConsoleMailer:
    def send(self, to, subject, text):
        bar = '-' * 60
        print(f'\n{bar}\n[email] to {to}: {subject}\n\n{text}{bar}\n', flush=True)


def ensure_prices(sc, config):
    """Products and prices in the sandbox for the tools and tiers in the
    config, found by lookup key (dev_...) and made only when missing or when
    the amount changed. Returns billing.py's TOOLS and TIERS."""
    wanted = {}   # lookup key -> (product name, amount, interval)
    for tool, name in config['tools'].items():
        for plan in ('month', 'year'):
            wanted[f'dev_{tool}_{plan}'] = (f'Setsuna {name} (local)', config[f'{plan}_cents'], plan)
    for n, t in config.get('tiers', {}).items():
        for plan in ('month', 'year'):
            wanted[f'dev_tier_{n}_{plan}'] = (f'Setsuna tools, any {n} (local)', t[f'{plan}_cents'], plan)
    have = {}
    keys = list(wanted)
    for i in range(0, len(keys), 10):
        found = sc.v1.prices.list(params={'lookup_keys': keys[i:i + 10], 'active': True, 'limit': 100}).to_dict()
        have.update({p['lookup_key']: p for p in found['data']})
    products, ids = {}, {}
    for key, (name, amount, plan) in wanted.items():
        p = have.get(key)
        if p and p['unit_amount'] == amount:
            ids[key] = p['id']
            continue
        product = p['product'] if p else products.get(name)
        if not product:
            product = sc.v1.products.create(params={'name': name, 'metadata': {'source': 'scripts/dev_billing.py'}}).id
        products[name] = product
        ids[key] = sc.v1.prices.create(params={
            'product': product, 'currency': 'usd', 'unit_amount': amount, 'lookup_key': key,
            'transfer_lookup_key': True, 'recurring': {'interval': plan}}).id
        print(f'[billing] made sandbox price {key}', flush=True)
    tools = {t: {'name': name, 'month': ids[f'dev_{t}_month'], 'year': ids[f'dev_{t}_year'],
                 'month_cents': config['month_cents'], 'year_cents': config['year_cents']}
             for t, name in config['tools'].items()}
    tiers = {n: {'month': ids[f'dev_tier_{n}_month'], 'year': ids[f'dev_tier_{n}_year'],
                 'month_cents': t['month_cents'], 'year_cents': t['year_cents']}
             for n, t in config.get('tiers', {}).items()}
    return tools, tiers


def ensure_portal(sc, config, config_path):
    """A customer portal configuration like the Terraform one, made once."""
    if config.get('portal'):
        return config['portal']
    portal = sc.v1.billing_portal.configurations.create(params={
        'name': 'Setsuna tools (local)',
        'business_profile': {'headline': 'Your Setsuna tools'},
        'features': {
            'invoice_history': {'enabled': True},
            'payment_method_update': {'enabled': True},
            'subscription_cancel': {'enabled': True, 'mode': 'at_period_end', 'proration_behavior': 'none'},
        },
    }).id
    config['portal'] = portal
    config_path.write_text(json.dumps(config, indent=1))
    return portal


def start(data, port, owner=True, email='owner@local'):
    """Set up billing.py for local use. Returns its lambda_handler, or None
    (with the reason printed) when the sandbox key isn't set."""
    key = os.environ.get('STRIPE_SANDBOX_KEY', '').strip()
    if not key:
        print('[billing] off: set STRIPE_SANDBOX_KEY to your sandbox secret key to try paying '
              '(infra/billing/README.md, "Run it locally")', flush=True)
        return None
    if not key.startswith(('sk_test_', 'rk_test_')):
        sys.exit('[billing] STRIPE_SANDBOX_KEY must be a sandbox key (sk_test_ or rk_test_). Never use a live key here.')
    try:
        import stripe
    except ImportError:
        sys.exit('[billing] the stripe package is missing: python3 -m pip install -r infra/billing/requirements.txt')

    config_path = data / 'billing-config.json'
    if not config_path.exists():
        data.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps(DEFAULT_CONFIG, indent=1))
    config = json.loads(config_path.read_text())
    sc = stripe.StripeClient(key, max_network_retries=2)
    tools, tiers = ensure_prices(sc, config)
    site = os.environ.get('SITE_URL', 'http://localhost:4321')
    os.environ.update({
        'TICKET_SECRET': 'local-dev-only-ticket', 'LINK_SECRET': 'local-dev-only-link',
        'SITE_URL': site, 'API_URL': f'http://localhost:{port}{PREFIX}',
        'GOOGLE_CLIENT_ID': 'local', 'ALLOWED_EMAILS': 'owner@local', 'OWNER_NOTIFY': 'owner@local',
        'STRIPE_MODE': 'test', 'PORTAL_CONFIG': ensure_portal(sc, config, config_path),
        'TOOLS': json.dumps(tools), 'TIERS': json.dumps(tiers),
        'CLOSED_TOOLS': json.dumps(config.get('closed', ['nutrition'])),
        'REASONS': json.dumps(['I want to try it for myself', 'Someone suggested it', 'Something else']),
    })
    sys.path.insert(0, str(ROOT / 'infra' / 'billing'))
    import billing
    billing.store = Store(data)
    billing.mailer = ConsoleMailer()
    billing._stripe = sc
    # Locally you're the owner, unless you started with --as someone: then
    # /requests refuses you, as it does for them on the real site.
    billing.authenticate_owner = (lambda event: None) if owner else (lambda event: (403, 'This account is not allowed'))
    billing.signed_in_email = lambda event: (email, None)   # whoever the preview runs as
    # /invite asks for Google sign-in; locally that's the preview's account too.
    billing.signed_in = lambda event: ({'email': email, 'name': email.split('@')[0], 'sub': 'dev',
                                        'exp': int(time.time()) + 3600, 'iat': int(time.time())}, None)

    def sync_loop():
        """Stand-in for the webhook: re-read what could have changed."""
        while True:
            time.sleep(SYNC_SECONDS)
            try:
                now = int(time.time())
                for req in billing.store.list_requests():
                    cur = (req.get('checkout') or {}).get('current')
                    if cur and req['status'] in ('approved', 'active'):
                        billing.sync_checkout(cur['id'], now)
                    for sub_id in {x['id'] for x in (req.get('subs') or {}).values() if x.get('status') == 'active'}:
                        billing.sync_subscription(sub_id, now)
            except Exception as e:
                print(f'[billing] sync failed: {type(e).__name__}: {e}', flush=True)

    threading.Thread(target=sync_loop, daemon=True).start()
    print(f'[billing] on, against your Stripe sandbox, at http://localhost:{port}{PREFIX}', flush=True)
    return billing.lambda_handler
