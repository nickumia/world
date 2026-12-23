"""Paid access to the tools (#232): invite requests, approval, Stripe
payment, and access that follows the subscription.

The flow: someone asks for one or more tools on the public request form;
the owner approves or denies on the private requests page; approval emails
one link to the site's /join page, a grid of the approved tools where they
tick what they want, pick monthly or yearly and pay once in Stripe Checkout
(two or more tools at once get the tier price for that many, if one is set); Stripe's webhook opens each paid tool in the tools' invite
table (life-tracker-users) and closes it again when that subscription ends.
One checkout is one subscription, which may hold several tools.

Routes (HTTP API, payload format 2.0):

  /request          public, no sign-in (same abuse limits as talk sign-ups)
    GET                                   -> {tools, reasons, ticket}
    POST {name, email, tools, reason, note?, ticket, website} -> {ok: true}

  /requests         owners only (Google sign-in, ALLOWED_EMAILS)
    GET                                   -> {requests: [...], now}
    POST {action: approve|deny|revoke|resend, ids: [...]}

  /offer            public, for the /join page (link from the approval email)
    GET ?r=<request>&k=<signature>        -> {name, state, tools, tiers, expires_at}
  /checkout         public, from the /join page
    POST {r, k, plan: month|year, picks: [tool ids]} -> {url}
        a fresh Stripe Checkout page for exactly those picks. Checkout pages
        only live a day, so the email links to /join and a page is made on
        click; an open page for the same picks is reused, any other closed.

  /portal           public, from the welcome email
    GET ?r=<request>&k=<signature>        -> 303 to Stripe's customer portal

  /stripe/webhook   Stripe events, signature checked on the raw body

  scheduled         {"sweep": true} once a day: one reminder for unpaid
                    invites, then expiry

Webhook rules (Stripe's production checklist): the signature is checked
first; the event only says *which* object changed, so the session or
subscription is fetched fresh from Stripe and acted on as it is now. That
makes duplicate, late and out-of-order events harmless, and a forged event
could only make us re-read Stripe. Every write is conditional on the state
it expects, so retries change nothing twice. Stripe calls that create
something carry an idempotency key built from our own ids.

Free access stays possible: payment is only one way a tool gets onto
someone's invite. Owners (ALLOWED_EMAILS) see every tool anyway, and
infra/lifegrowth/manage_users.py still gives anyone tools by hand. Tools
that payment opened are listed in the invite's `billed` set, and only those
are ever taken away by a cancellation, expiry or Revoke; a tool given by hand
is never touched by anything here.

Emails and names are never logged; errors log their type only.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time

try:
    import jwt   # PyJWT + cryptography, from the deps layer (requirements.txt)
except ImportError:
    jwt = None

try:
    import stripe   # from the deps layer (requirements.txt)
except ImportError:
    stripe = None

REQUESTS_TABLE = os.environ.get('REQUESTS_TABLE', '')
CODES_TABLE = os.environ.get('CODES_TABLE', '')   # invite links and group codes
USERS_TABLE = os.environ.get('USERS_TABLE', '')
TICKET_SECRET = os.environ.get('TICKET_SECRET', '').encode()
LINK_SECRET = os.environ.get('LINK_SECRET', '').encode()
STRIPE_KEY_PARAM = os.environ.get('STRIPE_KEY_PARAM', '')
STRIPE_MODE = os.environ.get('STRIPE_MODE', 'test')   # "test" or "live"; the key must match
WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', '')
API_URL = os.environ.get('API_URL', '').rstrip('/')
PORTAL_CONFIG = os.environ.get('PORTAL_CONFIG', '')
SITE_URL = os.environ.get('SITE_URL', 'https://setsunaya.com').rstrip('/')
MAIL_FROM = os.environ.get('MAIL_FROM', 'Setsuna <invites@setsunaya.com>')
REPLY_TO = os.environ.get('REPLY_TO', 'hello@setsunaya.com')
OWNER_NOTIFY = os.environ.get('OWNER_NOTIFY', '')   # gets a short note per new request; empty = none
PAY_LINK_DAYS = int(os.environ.get('PAY_LINK_DAYS', '7'))
REMINDER_DAYS = int(os.environ.get('REMINDER_DAYS', '4'))
INVITE_LINK_DAYS = int(os.environ.get('INVITE_LINK_DAYS', '30'))   # a personal link unused this long stops working
# {"checklist": {"name": "Checklist", "month": "price_...", "year": "price_...",
#                "month_cents": 100, "year_cents": 1000}, ...}
TOOLS = json.loads(os.environ.get('TOOLS') or '{}')
# Tools closed to new invites: the form shows them greyed out and refuses
# them, while people who already have one keep it, and approved requests can
# still be paid for. A JSON list of tool ids.
CLOSED_TOOLS = set(json.loads(os.environ.get('CLOSED_TOOLS') or '[]'))
# Price for buying N tools in one checkout ("any two", "all three"):
# {"2": {"month": "price_...", "year": "price_...", "month_cents": .., "year_cents": ..}}.
# Empty until tiers are set in TFVARS_BILLING; then each tool is priced alone.
TIERS = json.loads(os.environ.get('TIERS') or '{}')
REASONS = json.loads(os.environ.get('REASONS') or '[]')

DAY = 86400
MIN_FILL_SECONDS = 3
TICKET_MAX_AGE = 4 * 3600
MAX_BODY_BYTES = 4096
PLANS = ('month', 'year')
EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$')
ID_RE = re.compile(r'^[A-Za-z0-9_-]{16,32}$')

OPEN = ('pending', 'approved')          # waiting on the owner or on payment
BLOCKED = ('denied', 'revoked')         # can't ask again from the form...


def blocks(r):
    """...unless the owner pressed "Allow again" on that request."""
    return r['status'] in BLOCKED and not r.get('allowed_again_at')
LIVE_SUB = ('active', 'trialing', 'past_due')   # tool stays open (Stripe retries a failed card)
DEAD_SUB = ('canceled', 'unpaid', 'incomplete_expired')

# ---------------------------------------------------------------- storage


def _s(v):
    return {'S': v}


def _n(v):
    return {'N': str(int(v))}


def _from_item(item):
    """A requests-table item as a plain dict."""
    def conv(v):
        if 'S' in v:
            return v['S']
        if 'N' in v:
            return int(v['N'])
        if 'BOOL' in v:
            return v['BOOL']
        if 'L' in v:
            return [conv(x) for x in v['L']]
        if 'M' in v:
            return {k: conv(x) for k, x in v['M'].items()}
        if 'NULL' in v:
            return None
        raise ValueError('unsupported type')
    return {k: conv(v) for k, v in item.items()}


class DynamoStore:
    """Requests table (pk id, GSI email) and the tools' invite table."""

    def __init__(self):
        import boto3
        self.db = boto3.client('dynamodb')
        self.Conflict = self.db.exceptions.ConditionalCheckFailedException

    # ---- requests

    def put_request(self, req):
        item = {
            'id': _s(req['id']), 'email': _s(req['email']), 'name': _s(req['name']),
            'tools': {'L': [_s(t) for t in req['tools']]}, 'reason': _s(req['reason']),
            'status': _s(req['status']), 'created_at': _n(req['created_at']),
            'subs': {'M': {}}, 'checkout': {'M': {}},
        }
        if req.get('note'):
            item['note'] = _s(req['note'])
        self.db.put_item(TableName=REQUESTS_TABLE, Item=item, ConditionExpression='attribute_not_exists(#id)',
                         ExpressionAttributeNames={'#id': 'id'})

    def get_request(self, rid):
        res = self.db.get_item(TableName=REQUESTS_TABLE, Key={'id': _s(rid)}, ConsistentRead=True)
        return _from_item(res['Item']) if 'Item' in res else None

    def requests_for_email(self, email):
        out, kwargs = [], {'TableName': REQUESTS_TABLE, 'IndexName': 'email', 'KeyConditionExpression': 'email = :e',
                           'ExpressionAttributeValues': {':e': _s(email)}}
        while True:
            res = self.db.query(**kwargs)
            out += [_from_item(i) for i in res.get('Items', [])]
            if 'LastEvaluatedKey' not in res:
                return out
            kwargs['ExclusiveStartKey'] = res['LastEvaluatedKey']

    def list_requests(self):
        out, kwargs = [], {'TableName': REQUESTS_TABLE}
        while True:
            res = self.db.scan(**kwargs)
            out += [_from_item(i) for i in res.get('Items', [])]
            if 'LastEvaluatedKey' not in res:
                return out
            kwargs['ExclusiveStartKey'] = res['LastEvaluatedKey']

    def set_status(self, rid, new, expected, now, **fields):
        """Move a request to `new` only if its status is one of `expected`. True if it moved."""
        names, values = {'#st': 'status'}, {':new': _s(new), ':now': _n(now)}
        sets = ['#st = :new', 'updated_at = :now']
        for k, v in fields.items():
            names['#' + k] = k
            values[':' + k] = _n(v) if isinstance(v, int) else _s(v)
            sets.append(f'#{k} = :{k}')
        conds = []
        for i, e in enumerate(expected):
            values[f':e{i}'] = _s(e)
            conds.append(f':e{i}')
        try:
            self.db.update_item(
                TableName=REQUESTS_TABLE, Key={'id': _s(rid)},
                UpdateExpression='SET ' + ', '.join(sets),
                ConditionExpression=f'#st IN ({", ".join(conds)})',
                ExpressionAttributeNames=names, ExpressionAttributeValues=values)
            return True
        except self.Conflict:
            return False

    def set_once(self, rid, field, value):
        """Set a field that's written once (the Stripe customer, the reminder time). True if this call set it."""
        try:
            self.db.update_item(
                TableName=REQUESTS_TABLE, Key={'id': _s(rid)},
                UpdateExpression='SET #f = :v', ConditionExpression='attribute_exists(#id) AND attribute_not_exists(#f)',
                ExpressionAttributeNames={'#f': field, '#id': 'id'},
                ExpressionAttributeValues={':v': _n(value) if isinstance(value, int) else _s(value)})
            return True
        except self.Conflict:
            return False

    def replace_customer(self, rid, old, new):
        """Swap a stored Stripe customer that no longer exists for a new one. True if this call did it."""
        try:
            self.db.update_item(
                TableName=REQUESTS_TABLE, Key={'id': _s(rid)}, UpdateExpression='SET customer = :new',
                ConditionExpression='customer = :old', ExpressionAttributeValues={':new': _s(new), ':old': _s(old)})
            return True
        except self.Conflict:
            return False

    def set_checkout(self, rid, key, session_id, gen, sel=''):
        self.db.update_item(
            TableName=REQUESTS_TABLE, Key={'id': _s(rid)},
            UpdateExpression='SET checkout.#k = :c',
            ExpressionAttributeNames={'#k': key},
            ExpressionAttributeValues={':c': {'M': {'id': _s(session_id), 'gen': _n(gen), 'sel': _s(sel)}}})

    def set_sub(self, rid, tool, sub_id, plan, state, now, since=None):
        """Record a tool's subscription state. True if anything changed.
        `since` is when this subscription first opened the tool; a closed
        tool also gets `until`, so the owner page can show the period."""
        sub = {'id': _s(sub_id), 'plan': _s(plan), 'status': _s(state)}
        if since:
            sub['since'] = _n(since)
        if state != 'active':
            sub['until'] = _n(now)
        try:
            self.db.update_item(
                TableName=REQUESTS_TABLE, Key={'id': _s(rid)},
                UpdateExpression='SET subs.#t = :sub, updated_at = :now',
                ConditionExpression='attribute_not_exists(subs.#t) OR subs.#t.#id <> :id OR subs.#t.#st <> :state',
                ExpressionAttributeNames={'#t': tool, '#st': 'status', '#id': 'id'},
                ExpressionAttributeValues={':sub': {'M': sub},
                                           ':id': _s(sub_id), ':state': _s(state), ':now': _n(now)})
            return True
        except self.Conflict:
            return False

    def set_sub_end(self, rid, tool, ends_at):
        """Mark a tool as dropped from its plan, open until ends_at (None: not dropped)."""
        if ends_at is None:
            expr, values = 'REMOVE subs.#t.ends_at', {}
        else:
            expr, values = 'SET subs.#t.ends_at = :e', {':e': _n(ends_at)}
        self.db.update_item(
            TableName=REQUESTS_TABLE, Key={'id': _s(rid)}, UpdateExpression=expr,
            ConditionExpression='attribute_exists(subs.#t)', ExpressionAttributeNames={'#t': tool},
            **({'ExpressionAttributeValues': values} if values else {}))

    # ---- the tools' invite table (owned by infra/lifegrowth)

    def grant_tool(self, email, name, tool, now):
        """Add a paid tool to someone's invite, creating the invite if needed.
        The tool is also marked in `billed`, the tools that payment opened.
        A tool that's already on the invite (given by hand with manage_users.py)
        is left alone and not marked, so Stripe can never take it away."""
        try:
            self.db.update_item(
                TableName=USERS_TABLE, Key={'email': _s(email)},
                UpdateExpression=('SET tools = list_append(if_not_exists(tools, :none), :t), #r = if_not_exists(#r, :member), '
                                  '#n = if_not_exists(#n, :name), invited_at = if_not_exists(invited_at, :at) '
                                  'ADD billed :ts'),
                ConditionExpression='attribute_not_exists(email) OR NOT contains(tools, :tool)',
                ExpressionAttributeNames={'#r': 'role', '#n': 'name'},
                ExpressionAttributeValues={':none': {'L': []}, ':t': {'L': [_s(tool)]}, ':tool': _s(tool),
                                           ':ts': {'SS': [tool]}, ':member': _s('member'), ':name': _s(name),
                                           ':at': _s(time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(now)))})
        except self.Conflict:
            pass   # already has it (paid, or free by hand)

    def remove_tool(self, email, tool):
        """Take one paid tool off someone's invite; their other tools and their
        data stay. Only tools that payment opened (in `billed`) are ever
        removed: free access given by hand stays."""
        for _ in range(5):
            res = self.db.get_item(TableName=USERS_TABLE, Key={'email': _s(email)}, ConsistentRead=True)
            item = res.get('Item', {})
            tools = [t.get('S') for t in item.get('tools', {}).get('L', [])]
            if tool not in item.get('billed', {}).get('SS', []):
                return   # free access, or not on the invite: not ours to take away
            if tool not in tools:
                self.db.update_item(TableName=USERS_TABLE, Key={'email': _s(email)},
                                    UpdateExpression='DELETE billed :ts', ExpressionAttributeValues={':ts': {'SS': [tool]}})
                return
            i = tools.index(tool)
            try:
                self.db.update_item(
                    TableName=USERS_TABLE, Key={'email': _s(email)},
                    UpdateExpression=f'REMOVE tools[{i}] DELETE billed :ts',
                    ConditionExpression=f'tools[{i}] = :tool AND contains(billed, :tool)',
                    ExpressionAttributeValues={':tool': _s(tool), ':ts': {'SS': [tool]}})
                return
            except self.Conflict:
                continue   # the invite changed under us; read again
        raise RuntimeError('could not remove tool')

    def invite(self, email):
        """Someone's invite as {tools, disabled} (tools paid or given by hand), or None."""
        res = self.db.get_item(TableName=USERS_TABLE, Key={'email': _s(email)}, ConsistentRead=True)
        if 'Item' not in res:
            return None
        item = res['Item']
        return {'tools': [t.get('S') for t in item.get('tools', {}).get('L', [])],
                'disabled': bool(item.get('disabled', {}).get('BOOL'))}

    def list_people(self):
        """Everyone on the invite table, however they got there. `sub` (their
        Google account ID) only tells us whether they've signed in."""
        out, kwargs = [], {'TableName': USERS_TABLE}
        while True:
            res = self.db.scan(**kwargs)
            for it in res.get('Items', []):
                if it['email']['S'].startswith('tool:'):
                    continue   # a tool's call count (tool_calls)
                out.append({'email': it['email']['S'], 'name': it.get('name', {}).get('S', ''),
                            'tools': [t.get('S') for t in it.get('tools', {}).get('L', [])],
                            'billed': sorted(it.get('billed', {}).get('SS', [])),
                            'signed_in': 'sub' in it, 'disabled': bool(it.get('disabled', {}).get('BOOL')),
                            'invited_at': it.get('invited_at', {}).get('S', ''),
                            'last_used_at': int(it.get('last_used_at', {}).get('N', 0))})
            if 'LastEvaluatedKey' not in res:
                return out
            kwargs['ExclusiveStartKey'] = res['LastEvaluatedKey']

    def tool_calls(self, tool):
        """A tool's call counts, {field: number}; empty before its first call."""
        res = self.db.get_item(TableName=USERS_TABLE, Key={'email': _s(f'tool:{tool}')})
        return {k: int(v['N']) for k, v in res.get('Item', {}).items() if 'N' in v}

    # ---- invite links and group codes (codes table, pk id)

    def put_code(self, code):
        item = {'id': _s(code['id']), 'kind': _s(code['kind']), 'tool': _s(code['tool']), 'label': _s(code['label']),
                'max_uses': _n(code['max_uses']), 'uses': _n(0), 'claims': {'M': {}}, 'status': _s('on'),
                'created_at': _n(code['created_at']), 'expires_at': _n(code['expires_at'])}
        try:
            self.db.put_item(TableName=CODES_TABLE, Item=item, ConditionExpression='attribute_not_exists(#id)',
                             ExpressionAttributeNames={'#id': 'id'})
            return True
        except self.Conflict:
            return False   # that code is taken

    def get_code(self, cid):
        res = self.db.get_item(TableName=CODES_TABLE, Key={'id': _s(cid)}, ConsistentRead=True)
        return _from_item(res['Item']) if 'Item' in res else None

    def list_codes(self):
        out, kwargs = [], {'TableName': CODES_TABLE}
        while True:
            res = self.db.scan(**kwargs)
            out += [_from_item(i) for i in res.get('Items', [])]
            if 'LastEvaluatedKey' not in res:
                return out
            kwargs['ExclusiveStartKey'] = res['LastEvaluatedKey']

    def claim_code(self, cid, email, rid, now):
        """Use one of the code's places for this email, only while it's on,
        not past its end date, not full and not already used by them. True if
        this call used it."""
        try:
            self.db.update_item(
                TableName=CODES_TABLE, Key={'id': _s(cid)},
                UpdateExpression='SET claims.#e = :rid ADD uses :one',
                ConditionExpression='#st = :on AND uses < max_uses AND expires_at > :now AND attribute_not_exists(claims.#e)',
                ExpressionAttributeNames={'#e': email, '#st': 'status'},
                ExpressionAttributeValues={':rid': _s(rid), ':one': _n(1), ':on': _s('on'), ':now': _n(now)})
            return True
        except self.Conflict:
            return False

    def set_code_status(self, cid, status):
        try:
            self.db.update_item(
                TableName=CODES_TABLE, Key={'id': _s(cid)}, UpdateExpression='SET #st = :s',
                ConditionExpression='attribute_exists(#id)', ExpressionAttributeNames={'#st': 'status', '#id': 'id'},
                ExpressionAttributeValues={':s': _s(status)})
            return True
        except self.Conflict:
            return False


store = None


def get_store():
    global store
    if store is None:
        store = DynamoStore()
    return store

# ---------------------------------------------------------------- Stripe and email

_stripe = None


def plain(obj):
    """A Stripe result as plain dicts and lists (StripeObject isn't a dict since stripe 15)."""
    return obj.to_dict() if hasattr(obj, 'to_dict') else obj


def stripe_client():
    """A StripeClient with the secret key from SSM (SecureString), read once per container."""
    global _stripe
    if _stripe is None:
        if stripe is None:
            raise RuntimeError('stripe package missing')
        import boto3
        key = boto3.client('ssm').get_parameter(Name=STRIPE_KEY_PARAM, WithDecryption=True)['Parameter']['Value'].strip()
        want = 'live' if STRIPE_MODE == 'live' else 'test'
        if not re.match(rf'^(sk|rk)_{want}_', key):
            raise RuntimeError(f'the Stripe key in SSM is not a {want}-mode secret or restricted key')
        _stripe = stripe.StripeClient(key, max_network_retries=2)
    return _stripe


class SesMailer:
    def __init__(self):
        import boto3
        self.ses = boto3.client('sesv2')

    def send(self, to, subject, text):
        self.ses.send_email(
            FromEmailAddress=MAIL_FROM, Destination={'ToAddresses': [to]}, ReplyToAddresses=[REPLY_TO],
            Content={'Simple': {'Subject': {'Data': subject, 'Charset': 'UTF-8'},
                                'Body': {'Text': {'Data': text, 'Charset': 'UTF-8'}}}})


mailer = None


def mail(to, subject, text):
    """Send one email. False (logged by type only) if it failed."""
    global mailer
    try:
        if mailer is None:
            mailer = SesMailer()
        mailer.send(to, subject, text)
        return True
    except Exception as e:
        print(f'Email failed: {type(e).__name__}')
        return False

# ---------------------------------------------------------------- links


def sign(*parts):
    return hmac.new(LINK_SECRET, '|'.join(parts).encode(), hashlib.sha256).hexdigest()[:32]


def join_link(rid):
    return f'{SITE_URL}/join?r={rid}&k={sign("offer", rid)}'


def portal_link(rid):
    return f'{API_URL}/portal?r={rid}&k={sign("portal", rid)}'


def manage_link(rid):
    return f'{SITE_URL}/manage?r={rid}&k={sign("manage", rid)}'


def tool_link(tool):
    """The tool's own page: its id is its path on the site (web/data/tools.ts)."""
    return f'{SITE_URL}/{tool}'


def tool_name(tool):
    return TOOLS.get(tool, {}).get('name', tool)


def tool_list(tools):
    names = [tool_name(t) for t in tools]
    return names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]


def money(cents):
    return f'${cents // 100}' if cents % 100 == 0 else f'${cents / 100:.2f}'


def price_line():
    """'$1 a month or $10 a year' when every tool costs the same."""
    prices = {(t.get('month_cents'), t.get('year_cents')) for t in TOOLS.values()}
    if len(prices) != 1 or None in next(iter(prices)):
        return ''
    m, y = next(iter(prices))
    return f'{money(m)} a month or {money(y)} a year'


def first_name(req):
    return (req.get('name') or '').split(' ')[0] or 'there'

# ---------------------------------------------------------------- emails
# Plain text, short, from invites@ with replies to hello@ (#232).
# Signed from the desk of Setsuna (the tools' name on the site, /tools), except
# the two that bring bad news, which stay plain.


def email_got_it(req):
    mail(req['email'], 'Got your request',
         f"Hi {first_name(req)},\n\n"
         f"Thanks for asking about {tool_list(req['tools'])}. I read every request myself, and you'll hear back "
         "from me at this address.\n\n"
         "Nothing is charged unless your request is approved and you choose to pay.\n\n"
         "From the desk of Setsuna\n")


def email_owner(req):
    if OWNER_NOTIFY:
        mail(OWNER_NOTIFY, 'New tool request',
             f"A new request for {tool_list(req['tools'])} is waiting on the requests page:\n{SITE_URL}/requests\n")


def email_owner_claim(req, code):
    if OWNER_NOTIFY:
        what = 'personal invite link' if code['kind'] == 'link' else f"group code {code['id']}"
        mail(OWNER_NOTIFY, 'Invite used',
             f"{req['name']} ({req['email']}) used your {what} for {tool_name(code['tool'])} "
             f"(\"{code['label']}\"). The tool opens when they pay. You can see them on the requests page:\n"
             f"{SITE_URL}/requests\n")


def deadline(req):
    return time.strftime('%B %-d', time.gmtime(req['expires_at']))


def email_approved(req):
    each = f" Each tool is {price_line()}." if price_line() else ''
    return mail(req['email'], 'Your invite is ready',
                f"Hi {first_name(req)},\n\n"
                f"You're invited to {tool_list(req['tools'])}.{each} Pick what you'd like, monthly or yearly, "
                f"and pay here:\n{join_link(req['id'])}\n\n"
                f"The link works until {deadline(req)}. Once you've paid, I'll email you a link to each "
                f"tool. Sign in there with the Google account for {req['email']}.\n\n"
                "From the desk of Setsuna\n")


def email_reminder(req, unpaid):
    mail(req['email'], 'Your invite is still open',
         f"Hi {first_name(req)},\n\n"
         f"A gentle reminder that your invite to {tool_list(unpaid)} is still open until {deadline(req)}. "
         "After that it lapses, and you're welcome to request again later.\n\n"
         f"{join_link(req['id'])}\n\n"
         "From the desk of Setsuna\n")


def email_declined(req):
    mail(req['email'], 'About your request',
         f"Hi {first_name(req)},\n\n"
         f"Thank you for asking about {tool_list(req['tools'])}. I'm not able to offer access right now. "
         "Nothing was charged.\n\n"
         "Setsuna\n")


def email_welcome(req, tools):
    names = tool_list(tools)
    links = '\n'.join(tool_link(t) if len(tools) == 1 else f'{tool_name(t)}: {tool_link(t)}' for t in tools)
    mail(req['email'], f"{names} {'is' if len(tools) == 1 else 'are'} open",
         f"Hi {first_name(req)},\n\n"
         f"Thanks for subscribing. {names} {'is' if len(tools) == 1 else 'are'} open now:\n{links}\n\n"
         f"Sign in there with the Google account for {req['email']}.\n\n"
         f"To drop a tool or swap one for another, use this link:\n{manage_link(req['id'])}\n\n"
         f"To see your receipts, change your card or cancel, use this link:\n{portal_link(req['id'])}\n\n"
         "From the desk of Setsuna\n")


def email_revoked(req, refunded):
    amount = f'${refunded / 100:.2f}'
    mail(req['email'], 'Your access has ended',
         f"Hi {first_name(req)},\n\n"
         f"Your access to {tool_list(list(req.get('subs', {})) or req['tools'])} has ended and the subscription is "
         f"cancelled. {amount} is being refunded to your card; it can take 5 to 10 days to show.\n\n"
         "Setsuna\n")

# ---------------------------------------------------------------- sign-in (owners only)
# Same Google sign-in as the tools: Authorization: Bearer <ID token> issued
# to GOOGLE_CLIENT_ID, checked locally against Google's keys. Only
# ALLOWED_EMAILS may use /requests. Fails closed.

GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', '').strip()
ALLOWED_EMAILS = {e.strip().lower() for e in os.environ.get('ALLOWED_EMAILS', '').split(',') if e.strip()}
GOOGLE_CERTS_URL = 'https://www.googleapis.com/oauth2/v3/certs'
GOOGLE_ISSUERS = ['accounts.google.com', 'https://accounts.google.com']
CLOCK_SKEW_S = 60
_google_keys = None
_verified_tokens = {}


def google_keys():
    global _google_keys
    if _google_keys is None:
        if jwt is None:
            raise RuntimeError('PyJWT missing')
        _google_keys = jwt.PyJWKClient(GOOGLE_CERTS_URL, cache_jwk_set=True, lifespan=3600, timeout=5)
    return _google_keys


def verify_google_token(token):
    keys = google_keys()
    try:
        key = keys.get_signing_key_from_jwt(token)
        claims = jwt.decode(token, key.key, algorithms=['RS256'], audience=GOOGLE_CLIENT_ID, issuer=GOOGLE_ISSUERS,
                            leeway=CLOCK_SKEW_S, options={'require': ['exp', 'iat', 'iss', 'aud', 'sub']})
    except jwt.PyJWKClientConnectionError:
        raise
    except jwt.PyJWTError:
        return None
    if claims.get('email_verified') not in (True, 'true') or not isinstance(claims.get('email'), str):
        return None
    if not isinstance(claims.get('sub'), str) or not claims['sub']:
        return None
    return {'email': claims['email'].lower(), 'sub': claims['sub'], 'name': str(claims.get('name') or ''),
            'exp': int(claims['exp']), 'iat': int(claims['iat'])}


# ---------------------------------------------------------------- tool session (shared block)
# The same in infra/lifegrowth/lambda_function.py, infra/email-query/
# email_query.py and infra/billing/billing.py, from this line to the end
# marker (infra/lifegrowth/test_session.py checks they match).
#
# Google's ID token lasts an hour and the pages kept it per tab, so every new
# tab asked to sign in again. Once a lambda has accepted a Google sign-in
# under its own access rules, it hands the page a session token of its own
# (response header X-Setsuna-Session, HS256 with the secret below). The page
# keeps it in localStorage, so every tab and every reopen uses it instead of
# asking Google. Nothing else changes: each request still runs the same
# access checks (invite, disabled, tokens_after), so a removed or signed-out
# person is refused within the member cache (~60 s), as before.
#   - auth_time is when they signed in with Google. Renewals keep it, and the
#     tokens_after check compares against it, so `manage_users.py signout`
#     still ends every session at once, whichever lambda issued it.
#   - Lasts SESSION_DAYS; renewed at most once a day while in use, never
#     past SESSION_MAX_DAYS after the Google sign-in (then Google again).
#   - The secret is an SSM SecureString made by hand (never by Terraform, so
#     it stays out of state), read once per container and every 10 minutes.
#     Overwriting it signs everyone out (owners too). Unset or unreadable:
#     sessions are neither issued nor accepted, Google tokens work as before.
SESSION_SECRET_PARAM = os.environ.get('SESSION_SECRET_PARAM', '').strip()
SESSION_ISSUER = 'https://setsunaya.com/tools'
SESSION_AUDIENCE = 'setsuna-tools'
SESSION_HEADER = 'X-Setsuna-Session'
SESSION_DAYS = 30
SESSION_MAX_DAYS = 90
SESSION_RENEW_S = 86400
SESSION_SECRET_TTL_S = 600
SESSION_SECRET_RETRY_S = 60
_session_secret = {'value': None, 'next': 0.0}


def session_secret(now=None):
    """The shared session secret, or None if sessions are off."""
    now = time.time() if now is None else now
    if now < _session_secret['next']:
        return _session_secret['value']
    value, wait = None, SESSION_SECRET_TTL_S
    if SESSION_SECRET_PARAM and jwt is not None:
        try:
            import boto3
            value = boto3.client('ssm').get_parameter(
                Name=SESSION_SECRET_PARAM, WithDecryption=True)['Parameter']['Value'].strip()
        except Exception as e:
            code = getattr(e, 'response', {}).get('Error', {}).get('Code', '')
            print(f'Session secret unavailable: {type(e).__name__} {code}'.strip())
            if code != 'ParameterNotFound':   # a blip: keep the last good one, try again soon
                value, wait = _session_secret['value'], SESSION_SECRET_RETRY_S
        if value is not None and len(value) < 32:
            print('Session secret shorter than 32 characters: sessions off')
            value = None
    _session_secret.update(value=value, next=now + wait)
    return value


def is_session_token(token):
    """True for one of our session tokens (HS256); Google's are RS256."""
    try:
        return jwt is not None and jwt.get_unverified_header(token).get('alg') == 'HS256'
    except Exception:
        return False


def verify_session(token):
    """{email, sub, name, exp, iat, issued, session} for a valid session token, else None.
    iat is auth_time (the Google sign-in), so access checks treat it as before."""
    secret = session_secret()
    if not secret:
        return None
    try:
        c = jwt.decode(token, secret, algorithms=['HS256'], audience=SESSION_AUDIENCE, issuer=SESSION_ISSUER,
                       leeway=CLOCK_SKEW_S, options={'require': ['exp', 'iat', 'iss', 'aud', 'sub', 'auth_time']})
        auth_time, issued = int(c['auth_time']), int(c['iat'])
    except (jwt.PyJWTError, TypeError, ValueError):
        return None
    email, sub = c.get('email'), c.get('sub')
    if not isinstance(email, str) or not email or not isinstance(sub, str) or not sub:
        return None
    if time.time() > auth_time + SESSION_MAX_DAYS * 86400:
        return None
    return {'email': email.lower(), 'sub': sub, 'name': str(c.get('name') or ''), 'exp': int(c['exp']),
            'iat': auth_time, 'issued': issued, 'session': True}


def session_to_send(identity, now=None):
    """The session token to hand back with this response, or None: a new one after a
    Google sign-in, a renewed one at most once a day, none if sessions are off."""
    now = int(time.time() if now is None else now)
    if identity.get('session') and now - identity.get('issued', 0) < SESSION_RENEW_S:
        return None
    secret = session_secret()
    if not secret:
        return None
    auth_time = int(identity['iat'])
    exp = min(now + SESSION_DAYS * 86400, auth_time + SESSION_MAX_DAYS * 86400)
    if exp <= now + 3600 or (identity.get('session') and exp <= identity['exp']):
        return None   # at the cap: nothing to gain, Google signs them in again
    claims = {'iss': SESSION_ISSUER, 'aud': SESSION_AUDIENCE, 'sub': identity['sub'], 'email': identity['email'],
              'name': identity.get('name') or '', 'iat': now, 'exp': exp, 'auth_time': auth_time}
    return jwt.encode(claims, secret, algorithm='HS256')


def with_session(response, event):
    """Add the session token that authenticate() left on the event, if any."""
    token = event.get('_session_out')
    if token and isinstance(response, dict):
        response['headers'] = {**(response.get('headers') or {}), SESSION_HEADER: token}
    return response
# ---------------------------------------------------------------- end tool session (shared block)


def signed_in_email(event):
    """(email, None) for a valid sign-in, else (None, (status, message))."""
    identity, denied = signed_in(event)
    return (identity['email'], None) if identity else (None, denied)


def signed_in(event):
    """(identity, None) for a valid Google sign-in or session token, else (None, (status, message))."""
    if not GOOGLE_CLIENT_ID:
        print('Auth not configured: set GOOGLE_CLIENT_ID')
        return None, (500, 'Sign-in is not configured')
    auth = (event.get('headers') or {}).get('authorization', '')
    if not auth.lower().startswith('bearer '):
        return None, (401, 'Sign in required')
    token = auth[7:].strip()
    now = time.time()
    if is_session_token(token):
        identity = verify_session(token)   # our own session token (see "tool session")
        if not identity:
            return None, (401, 'Sign-in expired or invalid')
    else:
        identity = _verified_tokens.get(token)
        if not identity or identity['exp'] <= now:
            try:
                identity = verify_google_token(token)
            except Exception as e:
                print(f'Token verification failed: {type(e).__name__}')
                return None, (503, 'Could not verify sign-in, try again')
            if not identity:
                return None, (401, 'Sign-in expired or invalid')
            for t, ident in list(_verified_tokens.items()):
                if ident['exp'] <= now:
                    del _verified_tokens[t]
            _verified_tokens[token] = identity
    return identity, None


def authenticate_owner(event):
    """None if an owner is signed in, else (status, message)."""
    if not ALLOWED_EMAILS:
        print('Auth not configured: set ALLOWED_EMAILS')
        return 500, 'Sign-in is not configured'
    identity, denied = signed_in(event)
    if denied:
        return denied
    if identity['email'] not in ALLOWED_EMAILS:
        return 403, 'This account is not allowed'
    # Only an owner gets a session from here; /my-plan accepts one but
    # issues none, since it answers anyone with a Google account.
    try:
        event['_session_out'] = session_to_send(identity)
    except Exception as e:   # never fails the request: the page just keeps what it has
        print(f'Session not issued: {type(e).__name__}')
    return None

# ---------------------------------------------------------------- helpers


def reply(status, body):
    return {'statusCode': status, 'headers': {'Content-Type': 'application/json', 'Cache-Control': 'no-store'},
            'body': json.dumps(body)}


def redirect(url):
    return {'statusCode': 303, 'headers': {'Location': url, 'Cache-Control': 'no-store'}, 'body': ''}


def to_site(state):
    """Back to the request page, which explains the state (paid, expired, ...)."""
    return redirect(f'{SITE_URL}/request?state={state}')


def raw_body(event):
    body = event.get('body') or ''
    if event.get('isBase64Encoded'):
        return base64.b64decode(body)
    return body.encode('utf-8')


def read_json(event):
    try:
        body = raw_body(event)
    except Exception:
        return None
    if len(body) > MAX_BODY_BYTES:
        return None
    try:
        data = json.loads(body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def clean_text(value, limit):
    if not isinstance(value, str):
        return ''
    return ' '.join(value.split())[:limit]


def make_ticket(now):
    sig = hmac.new(TICKET_SECRET, f'request|{now}'.encode(), hashlib.sha256).hexdigest()[:32]
    return f'{now}.{sig}'


def ticket_ok(ticket, now):
    if not isinstance(ticket, str) or '.' not in ticket:
        return False
    issued, _, sig = ticket.partition('.')
    if not issued.isdigit():
        return False
    expected = make_ticket(int(issued)).partition('.')[2]
    return hmac.compare_digest(sig, expected) and MIN_FILL_SECONDS <= now - int(issued) <= TICKET_MAX_AGE


def held_tools(reqs):
    """Tools someone already has, or has an open request for."""
    held = set()
    for r in reqs:
        if r['status'] in OPEN:
            held.update(r['tools'])
        held.update(t for t, s in (r.get('subs') or {}).items() if s.get('status') == 'active')
    return held


def public_request(r):
    keys = ('id', 'email', 'name', 'tools', 'reason', 'note', 'status', 'created_at', 'decided_at', 'expires_at',
            'reminded_at', 'refunded', 'allowed_again_at', 'via')
    out = {k: r[k] for k in keys if k in r}
    out['subs'] = {t: {k: s[k] for k in ('plan', 'status', 'ends_at', 'since', 'until') if k in s}
                   for t, s in (r.get('subs') or {}).items()}
    return out


COUNTED_TOOLS = {'talks': 'Looseleaf', 'nutrition': 'Nutrition', 'checklist': 'Checklist', 'energy': 'Energy',
                 'tracker': 'Life tracker (archived)'}


def tool_usage(db, now):
    """Calls to each tool, for the owner's Usage tab: this month and last
    (UTC), a day on average since counting began, and the last one. None if
    the counts can't be read. Saved by the tools' own lambdas ("calls" in
    infra/lifegrowth/lambda_function.py); nothing in them says who called."""
    t = time.gmtime(now)
    before = (t.tm_year, t.tm_mon - 1) if t.tm_mon > 1 else (t.tm_year - 1, 12)
    try:
        counts = {tool: db.tool_calls(tool) for tool in COUNTED_TOOLS}
    except Exception as e:   # the requests themselves still load
        print(f'Usage not read: {type(e).__name__}')
        return None
    return [{'id': tool, 'name': COUNTED_TOOLS[tool], 'last_call_at': c.get('last_call_at'), 'since': c.get('counted_from'),
             'per_day': round(c.get('calls', 0) / max(1, (now - c.get('counted_from', now)) / 86400), 2),
             'this_month': c.get(f'calls_{t.tm_year}_{t.tm_mon:02d}', 0),
             'last_month': c.get('calls_%d_%02d' % before, 0)} for tool, c in counts.items()]


def everyone(db):
    """Every person with access, for the owner's People tab: the owners (from
    settings) and the whole invite table, including people added by hand who
    never made a request. None if the table can't be read: the page says so
    rather than showing part of a list as if it were all of it."""
    try:
        people = db.list_people()
    except Exception as e:   # the requests themselves still load
        print(f'People not listed: {type(e).__name__}')
        return None
    listed = {p['email'].lower() for p in people}
    owners = [{'email': e, 'name': '', 'tools': [], 'billed': [], 'signed_in': None, 'disabled': False, 'invited_at': '',
               'last_used_at': 0} for e in ALLOWED_EMAILS if e not in listed]
    rows = []
    for p in people + owners:
        # An owner's item may hold only their last use, so whether it has a
        # Google account ID says nothing.
        owner = p['email'].lower() in ALLOWED_EMAILS
        rows.append(dict(p, owner=owner, signed_in=None if owner else p['signed_in']))
    # Owners, then whoever used a tool most recently.
    return sorted(rows, key=lambda p: (not p['owner'], -p['last_used_at'], p['email']))

# ---------------------------------------------------------------- Stripe flows


def stripe_missing(e):
    """True for Stripe's "No such ..." error: an ID from the other mode (test
    vs live), or deleted."""
    return getattr(e, 'code', None) == 'resource_missing' or getattr(e, 'http_status', None) == 404


def customer_exists(cid):
    """A stored customer may be from test mode (requests made before going
    live) or deleted in the Dashboard; Stripe refuses those."""
    try:
        return not plain(stripe_client().v1.customers.retrieve(cid)).get('deleted')
    except Exception as e:
        if stripe_missing(e):
            return False
        raise


def ensure_customer(req):
    """The request's Stripe customer, made on first payment click (idempotent).
    One customer per person: an earlier request's is reused if Stripe still has it."""
    db, own = get_store(), req.get('customer')
    if own and customer_exists(own):
        return own
    found = own is None and next((r['customer'] for r in db.requests_for_email(req['email'])
                                  if r.get('customer') and customer_exists(r['customer'])), None)
    if found:
        db.set_once(req['id'], 'customer', found)
        return db.get_request(req['id'])['customer']
    key = f'customer-{req["id"]}' + (f'-{own[-8:]}' if own else '')
    cust = plain(stripe_client().v1.customers.create(
        params={'email': req['email'], 'name': req['name'], 'metadata': {'request_id': req['id']}},
        options={'idempotency_key': key}))
    if own:
        db.replace_customer(req['id'], own, cust['id'])
        print('Replaced a customer that Stripe no longer has')
    elif not db.set_once(req['id'], 'customer', cust['id']):
        return db.get_request(req['id'])['customer']
    return db.get_request(req['id'])['customer']


def expire_session(session_id):
    """Close an open Checkout page so it can't be paid. Quiet if it's already closed."""
    sc = stripe_client()
    try:
        s = plain(sc.v1.checkout.sessions.retrieve(session_id))
        if s['status'] == 'open':
            sc.v1.checkout.sessions.expire(session_id)
    except Exception as e:
        print(f'Could not expire a checkout session: {type(e).__name__}')


def expire_open_sessions(req):
    for c in (req.get('checkout') or {}).values():
        expire_session(c['id'])


def plan_of(sub):
    item = sub['items']['data'][0]
    return 'year' if item['price']['recurring']['interval'] == 'year' else 'month'


def refund_amount(paid_cents, plan, period_start, now, paid_at=None):
    """What Revoke refunds (#232): monthly gives back the whole current month;
    yearly gives back every month not yet finished, the current one included
    (same as monthly). An invoice paid mid-year (a tool added later) covered
    only the months left then, so it's refunded in that proportion. Rounded
    down to the cent."""
    if plan == 'month':
        return paid_cents
    month = 365.25 / 12 * DAY
    finished = int(max(0, now - period_start) // month)
    before = int(max(0, (paid_at or period_start) - period_start) // month)
    return paid_cents * max(0, 12 - finished) // max(1, 12 - before)


def refund_and_cancel(sub, now, prorate=True):
    """Refund what was paid for the current period (prorated, or in full) and
    cancel the subscription now. Returns the cents refunded. Safe to repeat:
    each refund has a fixed idempotency key and a cancelled subscription isn't
    cancelled again."""
    sc = stripe_client()
    refunded = 0
    start = sub['items']['data'][0]['current_period_start']
    invoices = plain(sc.v1.invoices.list(params={'subscription': sub['id'], 'status': 'paid',
                                                 'created': {'gte': start - DAY}, 'limit': 20}))
    for inv in invoices['data']:
        payments = plain(sc.v1.invoice_payments.list(params={'invoice': inv['id'], 'status': 'paid', 'limit': 10}))
        for p in payments['data']:
            pay = p.get('payment') or {}
            if pay.get('type') != 'payment_intent':
                continue
            paid = p['amount_paid']
            amount = refund_amount(paid, plan_of(sub), start, now, inv.get('created')) if prorate else paid
            if amount > 0:
                pi = pay['payment_intent']
                pi = pi['id'] if isinstance(pi, dict) else pi
                sc.v1.refunds.create(
                    params={'payment_intent': pi, 'amount': amount, 'reason': 'requested_by_customer',
                            'metadata': {'subscription': sub['id']}},
                    options={'idempotency_key': f'refund-{sub["id"]}-{inv["id"]}'})
                refunded += amount
            break
    if sub['status'] not in DEAD_SUB:
        sc.v1.subscriptions.cancel(sub['id'], params={'prorate': False, 'invoice_now': False})
    return refunded


def has_tool_elsewhere(email, tool, sub_id):
    """Another live subscription for the same person and tool (so ending this one keeps the tool)."""
    for r in get_store().requests_for_email(email):
        s = (r.get('subs') or {}).get(tool)
        if s and s.get('status') == 'active' and s.get('id') != sub_id:
            return True
    return False


def sub_tools(sub, key='tools'):
    """The (tool, request id) pairs a subscription opens, from its metadata
    "tools" ("checklist@<request>,nutrition@<request>"). A tool added later
    comes from a later request, so one subscription can span requests.
    key="dropping": tools taken off the plan that stay open until it renews."""
    md = sub.get('metadata') or {}
    out = []
    for part in (md.get(key) or '').split(','):
        tool, _, rid = part.partition('@')
        if tool:
            out.append((tool, rid or md.get('request_id', '')))
    return out


def pairs_text(pairs):
    return ','.join(f'{t}@{rid}' for t, rid in pairs)


def sync_subscription(sub_id, now):
    """Make access match the subscription as Stripe has it now."""
    sub = plain(stripe_client().v1.subscriptions.retrieve(sub_id))
    pairs, drops = sub_tools(sub), sub_tools(sub, 'dropping')
    db = get_store()
    reqs = {}
    for _, rid in pairs + drops:
        if rid not in reqs:
            reqs[rid] = db.get_request(rid) if ID_RE.match(rid) else None
    if (not pairs or any(not reqs[rid] or t not in reqs[rid]['tools'] for t, rid in pairs + drops)
            or any(r.get('customer') and r['customer'] != sub['customer'] for r in reqs.values())
            or len({r['email'] for r in reqs.values()}) != 1):
        print('Webhook: subscription is not one of ours, ignored')
        return
    first = reqs[pairs[0][1]]
    email = first['email']
    current = {(t, rid): (reqs[rid].get('subs') or {}).get(t) or {} for t, rid in pairs + drops}
    status = sub['status']

    if status in LIVE_SUB:
        twice = any(has_tool_elsewhere(email, t, sub_id) for t, _ in pairs)
        if any(r['status'] in BLOCKED for r in reqs.values()) or twice:
            # Paid after being denied or revoked, or paid twice for a tool
            # (two checkout pages open at once): give it all back.
            print('Webhook: unexpected payment, refunding in full')
            refund_and_cancel(sub, now, prorate=False)
            return
        if all(c.get('id') == sub_id and c.get('status') in ('revoked', 'ended') for c in current.values()):
            return   # this one is finished; Stripe's view will catch up
        plan, opened = plan_of(sub), []
        for t, rid in pairs:
            c = current[(t, rid)]
            db.set_sub(rid, t, sub_id, plan, 'active', now,
                       since=(c.get('since') if c.get('id') == sub_id else None) or now)
            if current[(t, rid)].get('id') != sub_id:
                opened.append(t)
            if email not in ALLOWED_EMAILS:
                db.grant_tool(email, reqs[rid]['name'], t, now)
        for rid in dict.fromkeys(rid for _, rid in pairs):
            db.set_status(rid, 'active', ('pending', 'approved', 'expired', 'ended', 'active'), now)
        if opened:
            email_welcome(first, opened)
        end_dropped(sub, drops, current, now)
        return

    if status in DEAD_SUB:
        for (t, rid), c in current.items():
            if c.get('id') == sub_id and c.get('status') == 'active':
                db.set_sub(rid, t, sub_id, c.get('plan', plan_of(sub)), 'ended', now, since=c.get('since'))
                if not has_tool_elsewhere(email, t, sub_id):
                    db.remove_tool(email, t)
        for rid in reqs:
            left = (db.get_request(rid).get('subs') or {}).values()
            if not any(x.get('status') == 'active' for x in left):
                db.set_status(rid, 'ended', ('active',), now)


def end_dropped(sub, drops, current, now):
    """Close the tools taken off a plan once it has renewed without them."""
    renewed = sub['items']['data'][0].get('current_period_start', 0)
    done = []
    for t, rid in drops:
        c = current[(t, rid)]
        if c.get('id') != sub['id'] or c.get('status') != 'active':
            done.append((t, rid))   # already closed (or never ours to close)
        elif c.get('ends_at') and (now >= c['ends_at'] or renewed >= c['ends_at']):
            close_tool(sub, t, rid, c.get('plan', plan_of(sub)), now)
            done.append((t, rid))
    if done:
        left = [x for x in drops if x not in done]
        stripe_client().v1.subscriptions.update(sub['id'], params={'metadata': {'dropping': pairs_text(left)}})


def close_tool(sub, tool, rid, plan, now):
    """One tool's part of a subscription is over: access goes (unless another
    plan of theirs has it), and the request ends when nothing on it is left."""
    db = get_store()
    req = db.get_request(rid)
    since = ((req.get('subs') or {}).get(tool) or {}).get('since')
    db.set_sub(rid, tool, sub['id'], plan, 'ended', now, since=since)
    if not has_tool_elsewhere(req['email'], tool, sub['id']):
        db.remove_tool(req['email'], tool)
    left = (db.get_request(rid).get('subs') or {}).values()
    if not any(x.get('status') == 'active' for x in left):
        db.set_status(rid, 'ended', ('active',), now)


def sync_checkout(session_id, now):
    s = plain(stripe_client().v1.checkout.sessions.retrieve(session_id))
    if s.get('mode') == 'subscription' and s.get('status') == 'complete' and s.get('subscription'):
        sub = s['subscription']
        sync_subscription(sub['id'] if isinstance(sub, dict) else sub, now)

# ---------------------------------------------------------------- routes


def handle_request_form(event, method):
    if not TICKET_SECRET:
        return reply(500, {'error': 'Requests are not configured'})
    now = int(time.time())
    if method == 'GET':
        return reply(200, {'tools': [{'id': t, 'name': tool_name(t), 'closed': t in CLOSED_TOOLS} for t in TOOLS],
                           'reasons': REASONS, 'ticket': make_ticket(now)})
    if method != 'POST':
        return reply(405, {'error': 'Method not allowed'})
    data = read_json(event)
    if data is None:
        return reply(400, {'error': 'Bad request'})
    if data.get('website'):
        return reply(200, {'ok': True})   # honeypot
    if not ticket_ok(data.get('ticket'), now):
        return reply(400, {'error': 'This form has expired or was sent too fast. Reload the page and try again.'})
    name = clean_text(data.get('name'), 100)
    email = data.get('email').strip().lower() if isinstance(data.get('email'), str) else ''
    tools = data.get('tools') if isinstance(data.get('tools'), list) else []
    tools = [t for t in TOOLS if t in tools]   # known tools, in a fixed order, no repeats
    reason = data.get('reason') if data.get('reason') in REASONS else ''
    note = clean_text(data.get('note'), 500)
    if not name:
        return reply(400, {'error': 'Add your name.'})
    if len(email) > 254 or not EMAIL_RE.match(email):
        return reply(400, {'error': 'That email address doesn\'t look right.'})
    if not tools:
        return reply(400, {'error': 'Pick at least one tool.'})
    closed = [t for t in tools if t in CLOSED_TOOLS]
    if closed:
        return reply(400, {'error': f"{tool_list(closed)} {'is' if len(closed) == 1 else 'are'}n't taking new people right now. "
                                    f"Untick {'it' if len(closed) == 1 else 'them'} to ask for the rest."})
    if not reason:
        return reply(400, {'error': 'Pick the reason that fits best.'})

    db = get_store()
    earlier = db.requests_for_email(email)
    if any(blocks(r) for r in earlier):
        return reply(200, {'ok': True})   # looks the same; they can email if they care (#232)
    wanted = [t for t in tools if t not in held_tools(earlier)]
    if not wanted:
        return reply(200, {'ok': True})   # already has or asked for these
    req = {'id': secrets.token_urlsafe(16), 'email': email, 'name': name, 'tools': wanted, 'reason': reason,
           'note': note, 'status': 'pending', 'created_at': now}
    db.put_request(req)
    email_got_it(req)
    email_owner(req)
    return reply(200, {'ok': True})


def handle_requests(event, method):
    denied = authenticate_owner(event)
    if denied:
        # no_access: a signed-in non-owner gets "Request access", not the page.
        body = {'error': denied[1], 'no_access': True} if denied[0] == 403 else {'error': denied[1]}
        return reply(denied[0], body)
    db = get_store()
    now = int(time.time())
    if method == 'GET':
        rows = sorted(db.list_requests(), key=lambda r: r['created_at'], reverse=True)
        return reply(200, {'requests': [public_request(r) for r in rows], 'people': everyone(db), 'usage': tool_usage(db, now), 'now': now})
    if method != 'POST':
        return reply(405, {'error': 'Method not allowed'})
    data = read_json(event)
    if data is None:
        return reply(400, {'error': 'Bad request'})
    action = data.get('action')
    if action not in ACTIONS:
        return reply(400, {'error': 'Unknown action'})
    ids = [i for i in data.get('ids', []) if isinstance(i, str) and ID_RE.match(i)][:50] \
        if isinstance(data.get('ids'), list) else []
    if not ids:
        return reply(400, {'error': 'Pick at least one request'})
    done, skipped = [], []
    for rid in ids:
        req = db.get_request(rid)
        ok = req is not None and ACTIONS[action](req, now)
        (done if ok else skipped).append(rid)
    return reply(200, {'done': done, 'skipped': skipped})


def approve(req, now):
    expires = now + PAY_LINK_DAYS * DAY
    if not get_store().set_status(req['id'], 'approved', ('pending',), now, decided_at=now, expires_at=expires):
        return False
    req.update(status='approved', decided_at=now, expires_at=expires)
    email_approved(req)
    return True


def resend(req, now):
    return req['status'] == 'approved' and email_approved(req)


def deny(req, now):
    if not get_store().set_status(req['id'], 'denied', OPEN, now, decided_at=now):
        return False
    expire_open_sessions(req)
    email_declined(req)
    return True


def revoke(req, now):
    """Close every tool on the request, cancel its subscriptions and refund (prorated)."""
    db = get_store()
    if req['status'] in OPEN:
        return deny(req, now)
    if not db.set_status(req['id'], 'revoked', ('active', 'ended', 'revoked'), now, decided_at=now):
        return False
    refunded, done = 0, set()
    for tool, x in (req.get('subs') or {}).items():
        if x.get('status') != 'active':
            continue
        if x['id'] not in done:   # one subscription can hold several tools
            sub = plain(stripe_client().v1.subscriptions.retrieve(x['id']))
            refunded += refund_and_cancel(sub, now)
            done.add(x['id'])
        db.set_sub(req['id'], tool, x['id'], x.get('plan', 'month'), 'revoked', now, since=x.get('since'))
        if not has_tool_elsewhere(req['email'], tool, x['id']):
            db.remove_tool(req['email'], tool)
    db.set_status(req['id'], 'revoked', ('revoked',), now, refunded=refunded)
    email_revoked(req, refunded)
    return True


def allow_again(req, now):
    """Lift a deny or revoke so they can ask again from the form. It sends
    nothing and opens nothing: a new request still waits for approval."""
    return req['status'] in BLOCKED and get_store().set_once(req['id'], 'allowed_again_at', now)


ACTIONS = {'approve': approve, 'deny': deny, 'revoke': revoke, 'resend': resend, 'allow': allow_again}


def offer_ok(rid, k):
    return bool(ID_RE.match(rid or '')) and isinstance(k, str) and hmac.compare_digest(k, sign('offer', rid))


def can_pay(req, now):
    return req['status'] in ('approved', 'active') and now < req.get('expires_at', 0)


def paid_tools(req):
    return {t for t, x in (req.get('subs') or {}).items() if x.get('status') == 'active'}


def price_items(tools, plan):
    """Price IDs for this many tools on one subscription: the tier for the
    count if one is set, otherwise one single price per tool."""
    tier = TIERS.get(str(len(tools))) if len(tools) > 1 else None
    return [tier[plan]] if tier else [TOOLS[t][plan] for t in tools]


def plan_to_join(email, plan):
    """The person's live subscription on this plan with the most tools, which
    new tools are added to: {"id", "tools": [...]}, or None."""
    subs = {}
    for r in get_store().requests_for_email(email):
        for t, x in (r.get('subs') or {}).items():
            if x.get('status') == 'active' and x.get('plan') == plan and not x.get('ends_at'):
                subs.setdefault(x['id'], []).append(t)
    if not subs:
        return None
    sid = max(subs, key=lambda k: (len(subs[k]), k))
    return {'id': sid, 'tools': sorted(set(subs[sid]))}


def cents(tools, plan):
    tier = TIERS.get(str(len(tools))) if len(tools) > 1 else None
    if tier:
        return tier.get(f'{plan}_cents')
    return sum(TOOLS.get(t, {}).get(f'{plan}_cents') or 0 for t in tools)


def handle_offer(params):
    """What the /join page shows: the approved tools, the tier prices (cents),
    and any plan of theirs the picks would be added to."""
    rid, k = params.get('r', ''), params.get('k', '')
    if not offer_ok(rid, k):
        return reply(404, {'state': 'invalid'})
    req = get_store().get_request(rid)
    if not req:
        return reply(404, {'state': 'invalid'})
    now = int(time.time())
    paid = paid_tools(req)
    state = 'open' if can_pay(req, now) else 'paid' if paid else 'expired'
    if state == 'open' and set(req['tools']) <= paid:
        state = 'paid'
    price = lambda v: {'month': v.get('month_cents'), 'year': v.get('year_cents')}   # noqa: E731
    tool = lambda t: {'id': t, 'name': tool_name(t), 'price': price(TOOLS.get(t, {}))}   # noqa: E731
    current = {}
    for plan in PLANS:
        base = plan_to_join(req['email'], plan)
        if base:
            current[plan] = {'tools': [tool(t) for t in base['tools'] if t in TOOLS]}
    return reply(200, {
        'name': first_name(req), 'state': state, 'expires_at': req.get('expires_at'),
        'tools': [dict(tool(t), paid=t in paid) for t in req['tools'] if t in TOOLS],
        'tiers': [{'count': int(n), 'price': price(v)} for n, v in sorted(TIERS.items(), key=lambda x: int(x[0]))],
        'current': current,
        # Signed by the same secret as this link, so it's theirs alone.
        'manage_url': manage_link(req['id']),
    })


def item_changes(sub, tools, plan):
    """Subscription item changes that make it bill for exactly these tools."""
    want = price_items(tools, plan)
    have = {it['price']['id']: it['id'] for it in sub['items']['data']}
    items = [{'id': iid, 'deleted': True} for pid, iid in have.items() if pid not in want]
    return items + [{'price': pid, 'quantity': 1} for pid in want if pid not in have]


def add_to_plan(req, base, tools, plan, confirm, now):
    """Add tools to a plan they already pay for, at the tier price for the new
    total. Stripe charges the difference for the rest of the period now, on
    the card already on file. Without confirm, only says what that costs."""
    sc = stripe_client()
    sub = plain(sc.v1.subscriptions.retrieve(base['id']))
    if sub['status'] not in LIVE_SUB or plan_of(sub) != plan:
        return None
    pairs = sub_tools(sub)
    every = [t for t, _ in pairs] + tools
    items = item_changes(sub, every, plan)
    if not confirm:
        preview = plain(sc.v1.invoices.create_preview(params={
            'customer': sub['customer'], 'subscription': sub['id'],
            'subscription_details': {'items': items, 'proration_behavior': 'always_invoice', 'proration_date': now}}))
        return reply(200, {'upgrade': {'plan': plan, 'now_cents': preview.get('amount_due'),
                                       'then_cents': cents(every, plan),
                                       'tools': [tool_name(t) for t in every]}})
    get_store().set_once(req['id'], 'customer', sub['customer'])
    md = {'tools': pairs_text(pairs + [(t, req['id']) for t in tools]), 'plan': plan}
    try:
        sc.v1.subscriptions.update(sub['id'], params={
            'items': items, 'metadata': md, 'proration_behavior': 'always_invoice', 'proration_date': now,
            # Charge now or change nothing: no half-added tools.
            'payment_behavior': 'error_if_incomplete',
        }, options={'idempotency_key': f'add-{sub["id"]}-{req["id"]}-{",".join(sorted(tools))}-{now // 600}'})
    except Exception as e:
        # Card declined or the bank wants to check it: nothing changed, so a
        # new Checkout page (where Stripe can ask for that) is used instead.
        print(f'Adding to a plan failed, using a new checkout: {type(e).__name__}')
        return None
    sync_subscription(sub['id'], now)   # open the tools now; the webhook repeats this harmlessly
    return reply(200, {'added': True})


def handle_checkout(event):
    """Pay for the picks on /join: added to a plan they already have on the
    same billing period, or else one new Stripe Checkout page (one subscription)."""
    data = read_json(event)
    if data is None:
        return reply(400, {'error': 'Bad request'})
    rid, k, plan = data.get('r', ''), data.get('k', ''), data.get('plan')
    picks = data.get('picks') if isinstance(data.get('picks'), list) else []
    if not offer_ok(rid, k) or plan not in PLANS:
        return reply(400, {'error': 'That link doesn\'t work. Use the whole link from the email.'})
    db = get_store()
    req = db.get_request(rid)
    now = int(time.time())
    if not req:
        return reply(400, {'error': 'That link doesn\'t work. Use the whole link from the email.'})
    if not can_pay(req, now):
        return reply(409, {'error': 'This invite has expired. You\'re welcome to send a new request.'})
    paid = paid_tools(req)
    tools = list(dict.fromkeys(x for x in picks if isinstance(x, str)))
    if any(t not in TOOLS or t not in req['tools'] for t in tools):
        return reply(400, {'error': 'Pick from the options on the page.'})
    if not tools:
        return reply(400, {'error': 'Pick at least one option.'})
    if any(t in paid for t in tools) or any(has_tool_elsewhere(req['email'], t, '') for t in tools):
        return reply(409, {'error': 'You already have one of those. Reload the page to see what\'s left.'})

    return start_payment(req, k, plan, tools, data, now)


def start_payment(req, k, plan, tools, data, now):
    """Added to a plan they already pay for on this billing period (when
    data allows), or else one Stripe Checkout page for exactly these tools,
    reusing an open page for the same picks."""
    rid = req['id']
    base = plan_to_join(req['email'], plan)
    if base and not data.get('separate'):
        res = add_to_plan(req, base, tools, plan, data.get('confirm') is True, now)
        if res:
            return res

    sc = stripe_client()
    sel = plan + ':' + ','.join(sorted(tools))
    cur, gen = (req.get('checkout') or {}).get('current'), 1
    if cur:
        try:
            s = plain(sc.v1.checkout.sessions.retrieve(cur['id']))
        except Exception as e:
            if not stripe_missing(e):
                raise
            s = {'status': 'gone'}   # from test mode, before going live
        if s['status'] == 'open' and cur.get('sel') == sel:
            return reply(200, {'url': s['url']})
        if s['status'] == 'open':
            expire_session(cur['id'])   # one open page per invite, so nobody pays twice
        gen = cur['gen'] + 1
    md = {'request_id': rid, 'tools': pairs_text([(t, rid) for t in tools]), 'plan': plan}
    s = plain(sc.v1.checkout.sessions.create(
        params={
            'mode': 'subscription', 'customer': ensure_customer(req), 'client_reference_id': rid,
            'line_items': [{'price': price, 'quantity': 1} for price in price_items(tools, plan)],
            'metadata': md, 'subscription_data': {'metadata': md},
            # t= lists what was paid for, so /join can link to those tools.
            'success_url': f'{SITE_URL}/join?r={rid}&k={k}&state=paid&t={",".join(sorted(tools))}',
            'cancel_url': f'{SITE_URL}/join?r={rid}&k={k}',
        },
        options={'idempotency_key': f'checkout-{rid}-{gen}'}))
    get_store().set_checkout(rid, 'current', s['id'], gen, sel)
    return reply(200, {'url': s['url']})


# ---------------------------------------------------------------- invite links and group codes
# A faster way in for people the owner already said yes to. Making a link or
# a code is the approval, done ahead of time, so it skips the request form
# and the wait on /requests:
#   link   one person: the first Google account that uses it gets it, and
#          nobody else can. Works for INVITE_LINK_DAYS unless turned off.
#   group  one code for a group (say, a team): up to max_uses people, each
#          with their own subscription on their own Google account, until an
#          end date. The owner can turn either off at any time.
# Both open /invite?c=<code>, which signs them in with Google and sends them
# straight to Stripe Checkout for that one tool (or to /join when it would
# join a plan they already pay for, so they see the new price first). Using
# one makes an approved request like any other, so payment, reminders,
# expiry, /manage, revoke and refunds all work as before.
#
#   /codes    owners only
#     GET                                   -> {codes: [...], tools, now}
#     POST {action: create, kind: link|group, tool, label, uses?, until?, code?}
#     POST {action: off|on, id}
#   /invite   public
#     GET ?c=<code>                         -> {state, kind, tool}
#     POST {c, plan} with Google sign-in    -> {url} (Stripe or /join), or {state: have, tool}
# A tool closed to new invites can't get a new link or code, and a group code
# stops working while its tool is closed. A personal link made before closing
# still works, like a request approved before closing.

GROUP_CODE_RE = re.compile(r'^[A-Z0-9-]{6,20}$')
CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'   # no 0/O or 1/I, for reading aloud
MAX_CODE_USES = 500
MAX_CODE_DAYS = 366

CODE_ERRORS = {
    'invalid': ('That invite doesn\u2019t work. Check you have the whole link or code.', 404),
    'off': ('This invite has been turned off. Ask the person who sent it for a new one.', 409),
    'ended': ('This invite has ended. Ask the person who sent it for a new one.', 409),
    'used': ('This link was already used by another Google account. Each link is for one person, so ask for your own.', 409),
    'full': ('Everyone this code was meant for has already signed up. Ask the person who sent it about another way in.', 409),
    'closed': ('{tool} isn\u2019t taking new people right now.', 409),
    'blocked': ('This invite can\u2019t be used with this Google account. If that seems wrong, email hello@setsunaya.com.', 403),
}


def invite_link(cid):
    return f'{SITE_URL}/invite?c={cid}'


def find_code(c):
    """The link or code someone typed or tapped, or None."""
    if not isinstance(c, str):
        return None
    c = c.strip()
    if not (ID_RE.match(c) or GROUP_CODE_RE.match(c.upper())):
        return None
    db = get_store()
    return db.get_code(c) or (db.get_code(c.upper()) if c != c.upper() else None)


def code_live(code, now):
    return code['status'] == 'on' and now < code['expires_at']


def code_state(code, now, email=None):
    """open, yours (this email already used it), or why it can't be used."""
    if not code or code['tool'] not in TOOLS:
        return 'invalid'
    if email and email in (code.get('claims') or {}):
        return 'yours'
    if code['status'] != 'on':
        return 'off'
    if now >= code['expires_at']:
        return 'ended'
    if code['uses'] >= code['max_uses']:
        return 'used' if code['kind'] == 'link' else 'full'
    if code['kind'] == 'group' and code['tool'] in CLOSED_TOOLS:
        return 'closed'
    return 'open'


def code_error(state, code=None):
    text, status = CODE_ERRORS[state]
    return reply(status, {'state': state, 'error': text.format(tool=tool_name(code['tool']) if code else 'This tool')})


def public_code(c):
    return {'id': c['id'], 'kind': c['kind'], 'tool': c['tool'], 'label': c['label'], 'uses': c['uses'],
            'max_uses': c['max_uses'], 'status': c['status'], 'created_at': c['created_at'],
            'expires_at': c['expires_at'], 'url': invite_link(c['id']),
            'claims': [{'email': e, 'request': rid} for e, rid in sorted((c.get('claims') or {}).items())]}


def new_code_id(kind):
    if kind == 'link':
        return secrets.token_urlsafe(16)
    return ''.join(secrets.choice(CODE_ALPHABET) for _ in range(8))


def create_code(data, now):
    """Make a personal link or a group code. Returns (reply status, body)."""
    kind, tool = data.get('kind'), data.get('tool')
    label = clean_text(data.get('label'), 80)
    if kind not in ('link', 'group'):
        return 400, {'error': 'Pick a personal link or a group code.'}
    if tool not in TOOLS:
        return 400, {'error': 'Pick a tool.'}
    if tool in CLOSED_TOOLS:
        return 400, {'error': f"{tool_name(tool)} is closed to new people. Open it to new invites first."}
    if not label:
        return 400, {'error': 'Add who it\u2019s for, so you can tell who used it.'}
    custom = ''
    if kind == 'link':
        uses, until = 1, now + INVITE_LINK_DAYS * DAY
    else:
        uses, until = data.get('uses'), data.get('until')
        if not isinstance(uses, int) or isinstance(uses, bool) or not 1 <= uses <= MAX_CODE_USES:
            return 400, {'error': f'Set how many people can use it (1 to {MAX_CODE_USES}).'}
        if not isinstance(until, int) or isinstance(until, bool) or not now < until <= now + MAX_CODE_DAYS * DAY:
            return 400, {'error': 'Pick a last day between tomorrow and a year from now.'}
        custom = (data.get('code') or '').strip().upper() if isinstance(data.get('code'), str) else ''
        if custom and not GROUP_CODE_RE.match(custom):
            return 400, {'error': 'A code is 6 to 20 letters, numbers or dashes.'}
    for _ in range(1 if custom else 5):
        code = {'id': custom or new_code_id(kind), 'kind': kind, 'tool': tool, 'label': label,
                'max_uses': uses, 'created_at': now, 'expires_at': until}
        if get_store().put_code(code):
            return 200, {'code': public_code(dict(code, uses=0, claims={}, status='on'))}
    return 409, {'error': 'That code is already taken. Try another.'}


def handle_codes(event, method):
    denied = authenticate_owner(event)
    if denied:
        body = {'error': denied[1], 'no_access': True} if denied[0] == 403 else {'error': denied[1]}
        return reply(denied[0], body)
    db = get_store()
    now = int(time.time())
    if method == 'GET':
        codes = sorted(db.list_codes(), key=lambda c: c['created_at'], reverse=True)
        return reply(200, {'codes': [public_code(c) for c in codes], 'now': now,
                           'tools': [{'id': t, 'name': tool_name(t), 'closed': t in CLOSED_TOOLS} for t in TOOLS]})
    if method != 'POST':
        return reply(405, {'error': 'Method not allowed'})
    data = read_json(event)
    if data is None:
        return reply(400, {'error': 'Bad request'})
    action = data.get('action')
    if action == 'create':
        return reply(*create_code(data, now))
    if action in ('off', 'on'):
        cid = data.get('id')
        if not isinstance(cid, str) or not db.get_code(cid):
            return reply(404, {'error': 'That link or code wasn\u2019t found. Reload the page.'})
        db.set_code_status(cid, action)
        return reply(200, {'ok': True})
    return reply(400, {'error': 'Unknown action'})


def has_paid_tool(reqs, tool):
    return any(((r.get('subs') or {}).get(tool) or {}).get('status') == 'active' for r in reqs)


def request_from_code(code, rid, email, name, now):
    """The approved request a link or code makes: one tool, ready to pay."""
    db = get_store()
    req = {'id': rid, 'email': email, 'name': name, 'tools': [code['tool']],
           'reason': 'Personal invite link' if code['kind'] == 'link' else 'Group code',
           'note': code['label'], 'status': 'pending', 'created_at': now}
    try:
        db.put_request(req)
    except Exception as e:
        if db.get_request(rid) is None:
            raise
        print(f'Request already saved: {type(e).__name__}')
    db.set_status(rid, 'approved', ('pending',), now, decided_at=now, expires_at=now + PAY_LINK_DAYS * DAY,
                  via=code['id'])
    return db.get_request(rid)


def use_code(code, email, name, plan, now):
    """Someone signed in with Google uses a link or code: an approved request
    for its tool (made once, or reused), then straight to payment."""
    state = code_state(code, now, email)
    if state not in ('open', 'yours'):
        return code_error(state, code)
    tool, db = code['tool'], get_store()
    reqs = db.requests_for_email(email)
    inv = db.invite(email)
    if any(blocks(r) for r in reqs) or (inv and inv['disabled']):
        return code_error('blocked')
    if email in ALLOWED_EMAILS or has_paid_tool(reqs, tool) or (inv and tool in inv['tools']):
        return reply(200, {'state': 'have', 'tool': tool})   # nothing to pay; the code stays unused

    req, fresh = None, False
    rid = (code.get('claims') or {}).get(email)
    if not rid:
        # Already approved for this tool from the form: use that, not a place on the code.
        req = next((r for r in sorted(reqs, key=lambda r: -r['created_at'])
                    if tool in r['tools'] and can_pay(r, now)), None)
    if not req and not rid:
        rid = secrets.token_urlsafe(16)
        if not db.claim_code(code['id'], email, rid, now):
            code = db.get_code(code['id'])   # it just filled up or ended, or they used it in another tab
            rid = (code.get('claims') or {}).get(email) if code else None
            if not rid:
                return code_error(code_state(code, now, email), code)
        else:
            fresh = True
    if not req:
        req = db.get_request(rid) or request_from_code(code, rid, email, name, now)
    if not can_pay(req, now):
        # Their earlier try lapsed unpaid (or they cancelled): open it again
        # while the code itself still works.
        if req['status'] not in ('approved', 'expired', 'ended') or not code_live(code, now) \
                or not db.set_status(req['id'], 'approved', ('approved', 'expired', 'ended'), now,
                                     decided_at=now, expires_at=now + PAY_LINK_DAYS * DAY):
            return code_error('ended')
        req = db.get_request(req['id'])
    if fresh:
        email_owner_claim(req, code)
    if plan_to_join(email, plan):
        return reply(200, {'url': join_link(req['id'])})   # joins a plan they have: /join shows the new price first
    return start_payment(req, sign('offer', req['id']), plan, [tool], {}, now)


def handle_invite(event, method, params):
    now = int(time.time())
    if method == 'GET':
        code = find_code(params.get('c'))
        state = code_state(code, now)
        if state == 'invalid':
            return reply(404, {'state': state})
        t = TOOLS[code['tool']]
        return reply(200, {'state': state, 'kind': code['kind'],
                           'tool': {'id': code['tool'], 'name': tool_name(code['tool']),
                                    'price': {'month': t.get('month_cents'), 'year': t.get('year_cents')}}})
    if method != 'POST':
        return reply(405, {'error': 'Method not allowed'})
    data = read_json(event)
    if data is None:
        return reply(400, {'error': 'Bad request'})
    identity, denied = signed_in(event)
    if denied:
        return reply(denied[0], {'error': denied[1]})
    email = identity['email']
    name = clean_text(identity.get('name'), 100) or email.split('@')[0]
    plan = data.get('plan') if data.get('plan') in PLANS else 'month'
    return use_code(find_code(data.get('c')), email, name, plan, now)

# ---------------------------------------------------------------- managing a plan
# /manage?r=<request>&k=<signature>, linked from the welcome email. It shows
# every plan the person pays for (by the request's email) and lets them:
#   drop   take a tool off a plan with two or more; it stays open until the
#          plan renews, which is then billed at the price for what's left.
#          Nothing is refunded (Stripe keeps its fee on refunds).
#   undo   put a dropped tool back before then.
#   swap   change one tool for another that the owner approved and that isn't
#          paid yet; same number of tools, so the same price, nothing charged.
# Cancelling a whole plan, receipts and the card stay in Stripe's portal.


def manage_ok(rid, k):
    return bool(ID_RE.match(rid or '')) and isinstance(k, str) and hmac.compare_digest(k, sign('manage', rid))


def my_subs(email):
    """{subscription id: [(tool, request id)]} for the person's live plans."""
    out = {}
    for r in get_store().requests_for_email(email):
        for t, x in (r.get('subs') or {}).items():
            if x.get('status') == 'active':
                out.setdefault(x['id'], []).append((t, r['id']))
    return out


def swap_options(email, now):
    """Tools the owner approved for this person that they don't have yet:
    {tool: request id}."""
    out = {}
    held = {t for pairs in my_subs(email).values() for t, _ in pairs}
    for r in get_store().requests_for_email(email):
        if can_pay(r, now):
            for t in r['tools']:
                if t in TOOLS and t not in held and t not in paid_tools(r):
                    out.setdefault(t, r['id'])
    return out


def plan_view(email, now):
    plans = []
    for sid in my_subs(email):
        sub = plain(stripe_client().v1.subscriptions.retrieve(sid))
        if sub['status'] not in LIVE_SUB:
            continue
        tools, drops, plan = [t for t, _ in sub_tools(sub)], [t for t, _ in sub_tools(sub, 'dropping')], plan_of(sub)
        item = sub['items']['data'][0]
        plans.append({
            'id': sid, 'plan': plan,
            'tools': [{'id': t, 'name': tool_name(t)} for t in tools],
            'dropping': [{'id': t, 'name': tool_name(t)} for t in drops],
            'cents': cents(tools, plan), 'renews_at': item.get('current_period_end'),
            'cancelling': bool(sub.get('cancel_at_period_end') or sub.get('cancel_at')),
        })
    plans.sort(key=lambda x: x['plan'])
    options = swap_options(email, now)
    return {
        'plans': plans,
        'swaps': [{'id': t, 'name': tool_name(t)} for t in options],
        # Adding goes through /join, which shows the new price and asks first.
        'adds': [{'id': t, 'name': tool_name(t), 'url': join_link(rid)} for t, rid in options.items()],
    }


def change_plan(req, data, now):
    """drop / undo / swap on one of the person's plans. Returns an error text or None."""
    action, sid, tool = data.get('action'), data.get('plan'), data.get('tool')
    email = req['email']
    if sid not in my_subs(email) or not isinstance(tool, str):
        return 'That plan isn\'t one of yours. Reload the page.'
    sc = stripe_client()
    sub = plain(sc.v1.subscriptions.retrieve(sid))
    pairs, drops, plan = sub_tools(sub), sub_tools(sub, 'dropping'), plan_of(sub)
    if sub['status'] not in LIVE_SUB or sub.get('cancel_at_period_end') or sub.get('cancel_at'):
        return 'This plan is ending, so it can\'t be changed.'
    owners = {rid for _, rid in pairs + drops}
    if any((get_store().get_request(rid) or {}).get('email') != email for rid in owners):
        return 'That plan isn\'t one of yours. Reload the page.'
    pair = next((x for x in pairs if x[0] == tool), None)
    end = sub['items']['data'][0].get('current_period_end')

    if action == 'drop':
        if not pair:
            return 'That tool isn\'t on this plan. Reload the page.'
        if len(pairs) < 2:
            return 'This is the only tool on the plan: cancel the plan instead.'
        keep = [x for x in pairs if x != pair]
        update = {'tools': pairs_text(keep), 'dropping': pairs_text(drops + [pair])}
        tools_after = [t for t, _ in keep]
    elif action == 'undo':
        back = next((x for x in drops if x[0] == tool), None)
        if not back:
            return 'That tool isn\'t being dropped. Reload the page.'
        keep = pairs + [back]
        update = {'tools': pairs_text(keep), 'dropping': pairs_text([x for x in drops if x != back])}
        tools_after = [t for t, _ in keep]
    elif action == 'swap':
        new = data.get('to')
        rid2 = swap_options(email, now).get(new) if isinstance(new, str) else None
        if not pair or not rid2:
            return 'That swap isn\'t possible. Reload the page.'
        keep = [(new, rid2) if x == pair else x for x in pairs]
        update = {'tools': pairs_text(keep)}
        tools_after = [t for t, _ in keep]
    else:
        return 'Pick something to change.'

    # proration "none": nothing is charged or credited now; the plan renews
    # at the price for what's on it then.
    sc.v1.subscriptions.update(sid, params={
        'items': item_changes(sub, tools_after, plan), 'metadata': update, 'proration_behavior': 'none',
    }, options={'idempotency_key': f'{action}-{sid}-{tool}-{data.get("to") or ""}-{now // 600}'})
    db = get_store()
    if action == 'drop':
        db.set_sub_end(pair[1], tool, end or now)
    elif action == 'undo':
        db.set_sub_end(back[1], tool, None)
    else:
        db.set_once(rid2, 'customer', sub['customer'])
        expire_open_sessions(db.get_request(rid2))   # nobody pays for it twice
        close_tool(sub, tool, pair[1], plan, now)
        sync_subscription(sid, now)                   # opens the new tool, with its welcome email
    return None


def handle_manage(event, method, params):
    data = read_json(event) if method == 'POST' else params
    if data is None:
        return reply(400, {'error': 'Bad request'})
    rid, k = data.get('r', ''), data.get('k', '')
    req = get_store().get_request(rid) if manage_ok(rid, k) else None
    if not req:
        return reply(404, {'error': 'That link doesn\'t work. Use the whole link from your welcome email.'})
    now = int(time.time())
    if method == 'POST':
        error = change_plan(req, data, now)
        if error:
            return reply(409, {'error': error})
    view = plan_view(req['email'], now)
    view['portal'] = portal_link(rid) if req.get('customer') else None
    return reply(200, view)


def handle_my_plan(event):
    """The signed-in person's link to /manage, for the tools' top bar.
    url is None when they pay for nothing (free access, or no plan yet)."""
    email, denied = signed_in_email(event)
    if denied:
        return reply(denied[0], {'error': denied[1]})
    live = [r for r in get_store().requests_for_email(email)
            if r.get('customer') and any(x.get('status') == 'active' for x in (r.get('subs') or {}).values())]
    if not live:
        return reply(200, {'url': None})
    newest = max(live, key=lambda r: r['created_at'])
    return reply(200, {'url': manage_link(newest['id'])})


def handle_portal(params):
    rid, k = params.get('r', ''), params.get('k', '')
    if not (ID_RE.match(rid) and isinstance(k, str) and hmac.compare_digest(k, sign('portal', rid))):
        return to_site('invalid')
    req = get_store().get_request(rid)
    if not req or not req.get('customer'):
        return to_site('invalid')
    params = {'customer': req['customer'], 'return_url': SITE_URL}
    if PORTAL_CONFIG:
        params['configuration'] = PORTAL_CONFIG
    s = plain(stripe_client().v1.billing_portal.sessions.create(params=params))
    return redirect(s['url'])


def handle_webhook(event):
    if not WEBHOOK_SECRET:
        print('STRIPE_WEBHOOK_SECRET is not set')
        return reply(500, {'error': 'not configured'})
    sig = (event.get('headers') or {}).get('stripe-signature', '')
    try:
        evt = plain(stripe_client().construct_event(raw_body(event), sig, WEBHOOK_SECRET))
    except Exception as e:
        print(f'Webhook refused: {type(e).__name__}')
        return reply(400, {'error': 'bad signature'})
    if bool(evt.get('livemode')) != (STRIPE_MODE == 'live'):
        return reply(200, {'ignored': True})
    kind, obj = evt['type'], evt['data']['object']
    now = int(time.time())
    if kind.startswith('checkout.session.'):
        sync_checkout(obj['id'], now)
    elif kind.startswith('customer.subscription.'):
        sync_subscription(obj['id'], now)
    return reply(200, {'ok': True})


def sweep(now):
    """Daily: one reminder for an unpaid invite, then expiry (#232), and
    closing tools dropped from a plan once it has renewed."""
    db = get_store()
    reminded = expired = 0
    due = {x['id'] for req in db.list_requests() for x in (req.get('subs') or {}).values()
           if x.get('status') == 'active' and x.get('ends_at') and now >= x['ends_at']}
    for sid in due:
        sync_subscription(sid, now)
    for req in db.list_requests():
        if req['status'] != 'approved' or 'expires_at' not in req:
            continue
        if now >= req['expires_at']:
            if db.set_status(req['id'], 'expired', ('approved',), now):
                expire_open_sessions(req)
                expired += 1
        elif now >= req.get('decided_at', now) + REMINDER_DAYS * DAY and db.set_once(req['id'], 'reminded_at', now):
            unpaid = [t for t in req['tools'] if ((req.get('subs') or {}).get(t) or {}).get('status') != 'active']
            if unpaid:
                email_reminder(req, unpaid)
                reminded += 1
    print(f'Sweep: {reminded} reminded, {expired} expired')
    return {'reminded': reminded, 'expired': expired}


def lambda_handler(event, context):
    if event.get('sweep'):
        return sweep(int(time.time()))
    http = (event.get('requestContext') or {}).get('http') or {}
    method = http.get('method', '')
    path = (event.get('rawPath') or '').rstrip('/')
    params = event.get('queryStringParameters') or {}
    if method == 'OPTIONS':
        return {'statusCode': 204, 'body': ''}
    try:
        if path.endswith('/stripe/webhook') and method == 'POST':
            return handle_webhook(event)
        if path.endswith('/requests'):
            return with_session(handle_requests(event, method), event)
        if path.endswith('/codes'):
            return with_session(handle_codes(event, method), event)
        if path.endswith('/invite') and method in ('GET', 'POST'):
            return handle_invite(event, method, params)
        if path.endswith('/request'):
            return handle_request_form(event, method)
        if path.endswith('/offer') and method == 'GET':
            return handle_offer(params)
        if path.endswith('/checkout') and method == 'POST':
            return handle_checkout(event)
        if path.endswith('/portal') and method == 'GET':
            return handle_portal(params)
        if path.endswith('/my-plan') and method == 'GET':
            return handle_my_plan(event)
        if path.endswith('/plan') and method in ('GET', 'POST'):
            return handle_manage(event, method, params)
        return reply(404, {'error': 'Not found'})
    except Exception as e:
        # Type only: requests hold names and email addresses. A 500 on the
        # webhook makes Stripe retry it later, which is what we want.
        # Stripe's error code (like resource_missing) says which call failed, without anyone's details.
        # Our own RuntimeErrors (stripe_client, google_keys, remove_tool) say
        # what's misconfigured and hold no one's details, so they're logged whole.
        code = getattr(e, 'code', None)
        detail = f': {e}' if type(e) is RuntimeError else (f' ({code})' if isinstance(code, str) else '')
        print(f'Unhandled error: {type(e).__name__}{detail}')
        return reply(500, {'error': 'Something went wrong, try again'})
