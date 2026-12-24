"""Email sign-ups for talks: people at a talk leave their email so the
materials can be sent to them afterwards. Each talk has its own list.

Two routes (HTTP API, payload format 2.0):

  /signup   public, no sign-in
    GET  ?t=<slug>          -> {title, open, ticket, logo?}
    POST {t, email, name?, ticket, website}  -> {ok: true}

  /talks    Google sign-in (same as the other tools): owners, and members
            whose invite lists the "talks" tool (#229). Each person sees
            and changes only the talks they host.
    GET                     -> {talks: [...]}
    GET  ?t=<slug>          -> {talk, signups: [...]}
    POST {action: "create", title, days?, cap?}
    POST {action: "update", t, open?, days?}
    POST {action: "logo", t, image}   base64 PNG, JPEG or WebP; "" removes it
    POST {action: "delete", t}
    GET  ?export=1          -> every talk they host, with its sign-ups
    POST {action: "delete_all_data", confirm: "delete"}
  The last two also work for a member whose access to talks ended, the same
  as the other tools (infra/lifegrowth): what they saved stays theirs to
  take or delete. Nothing else does, and their sign-up forms are closed.

Abuse limits on the public route (API Gateway also throttles the stage):
  - the talk must exist, be open and not past its closing time; slugs end
    in a random suffix so nobody can guess a talk they weren't at
  - each talk has a cap on sign-ups, checked in the same transaction that
    adds the email, so the cap and de-duplication can't race
  - a signed "ticket" from the GET must come back with the POST, at least
    MIN_FILL_SECONDS later and within TICKET_MAX_AGE (stops blind POSTs
    and instant bot submits)
  - a hidden "website" field (honeypot): filled in -> silently dropped
  - strict email check and size limits; small bodies only
  - nothing here ever sends email, and emails are never logged
A repeat sign-up answers the same as a new one, so the endpoint can't be
used to check whether an address is on a list.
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
    import jwt   # PyJWT + cryptography, from the deps layer (requirements.txt, build_layer.sh)
except ImportError:   # layer missing, or local dev without it: /talks answers 503, /signup unaffected
    jwt = None

TALKS_TABLE = os.environ.get('TALKS_TABLE', '')
SIGNUPS_TABLE = os.environ.get('SIGNUPS_TABLE', '')
LOGOS_TABLE = os.environ.get('LOGOS_TABLE', '')

MIN_FILL_SECONDS = 3
TICKET_MAX_AGE = 4 * 3600
MAX_BODY_BYTES = 2048
MAX_LOGO_BYTES = 60 * 1024   # the page shrinks pictures to fit (web/tracker/talks.html)
MAX_TALKS_BODY_BYTES = MAX_LOGO_BYTES * 4 // 3 + MAX_BODY_BYTES   # base64 is a third bigger
DEFAULT_DAYS, MAX_DAYS = 7, 60
DEFAULT_CAP, MAX_CAP = 500, 5000
EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$')
SLUG_RE = re.compile(r'^[a-z0-9-]{3,64}$')

# ---------------------------------------------------------------- storage


class DynamoStore:
    """Three tables: talks (pk slug), signups (pk talk, sk email) and logos
    (pk slug). Logos are apart because every sign-up updates the talk, and
    DynamoDB bills and slows by the size of the whole item."""

    def __init__(self):
        import boto3
        self.db = boto3.client('dynamodb')

    @staticmethod
    def _talk(item):
        return {
            'slug': item['slug']['S'],
            'title': item['title']['S'],
            'created_at': int(item['created_at']['N']),
            'closes_at': int(item['closes_at']['N']),
            'open': item['open']['BOOL'],
            'count': int(item['count']['N']),
            'cap': int(item['cap']['N']),
            'host': item.get('host', {}).get('S'),   # Google account ID; None = from before hosts (owners')
            'host_email': item.get('host_email', {}).get('S'),   # finds the host's invite (see host_active)
        }

    def get_talk(self, slug):
        res = self.db.get_item(TableName=TALKS_TABLE, Key={'slug': {'S': slug}}, ConsistentRead=True)
        return self._talk(res['Item']) if 'Item' in res else None

    def list_talks(self):
        talks, kwargs = [], {'TableName': TALKS_TABLE}
        while True:
            res = self.db.scan(**kwargs)
            talks += [self._talk(i) for i in res.get('Items', [])]
            if 'LastEvaluatedKey' not in res:
                return talks
            kwargs['ExclusiveStartKey'] = res['LastEvaluatedKey']

    def create_talk(self, talk):
        """False if the slug is taken."""
        try:
            self.db.put_item(
                TableName=TALKS_TABLE,
                Item={
                    'slug': {'S': talk['slug']}, 'title': {'S': talk['title']},
                    'created_at': {'N': str(talk['created_at'])}, 'closes_at': {'N': str(talk['closes_at'])},
                    'open': {'BOOL': talk['open']}, 'count': {'N': '0'}, 'cap': {'N': str(talk['cap'])},
                    'host': {'S': talk['host']}, 'host_email': {'S': talk['host_email']},
                },
                ConditionExpression='attribute_not_exists(slug)',
            )
            return True
        except self.db.exceptions.ConditionalCheckFailedException:
            return False

    def update_talk(self, slug, fields):
        sets, values, names = [], {}, {}
        for k, v in fields.items():
            names['#' + k] = k
            values[':' + k] = {'BOOL': v} if isinstance(v, bool) else {'S': v} if isinstance(v, str) else {'N': str(v)}
            sets.append(f'#{k} = :{k}')
        try:
            self.db.update_item(
                TableName=TALKS_TABLE, Key={'slug': {'S': slug}},
                UpdateExpression='SET ' + ', '.join(sets),
                ConditionExpression='attribute_exists(slug)',
                ExpressionAttributeNames=names, ExpressionAttributeValues=values,
            )
            return True
        except self.db.exceptions.ConditionalCheckFailedException:
            return False

    def add_signup(self, slug, email, name, now):
        """'added', 'duplicate', or 'refused' (closed, full or gone)."""
        signup = {'talk': {'S': slug}, 'email': {'S': email}, 'created_at': {'N': str(now)}}
        if name:
            signup['name'] = {'S': name}
        try:
            self.db.transact_write_items(TransactItems=[
                {'Put': {
                    'TableName': SIGNUPS_TABLE, 'Item': signup,
                    'ConditionExpression': 'attribute_not_exists(email)',
                }},
                {'Update': {
                    'TableName': TALKS_TABLE, 'Key': {'slug': {'S': slug}},
                    'UpdateExpression': 'SET #c = #c + :one',
                    'ConditionExpression': '#o = :true AND closes_at > :now AND #c < cap',
                    'ExpressionAttributeNames': {'#c': 'count', '#o': 'open'},
                    'ExpressionAttributeValues': {':one': {'N': '1'}, ':true': {'BOOL': True}, ':now': {'N': str(now)}},
                }},
            ])
            return 'added'
        except self.db.exceptions.TransactionCanceledException as e:
            reasons = [r.get('Code') for r in e.response.get('CancellationReasons', [])]
            if reasons and reasons[0] == 'ConditionalCheckFailed':
                return 'duplicate'
            if len(reasons) > 1 and reasons[1] == 'ConditionalCheckFailed':
                return 'refused'
            raise

    def list_signups(self, slug):
        rows, kwargs = [], {
            'TableName': SIGNUPS_TABLE,
            'KeyConditionExpression': 'talk = :t',
            'ExpressionAttributeValues': {':t': {'S': slug}},
        }
        while True:
            res = self.db.query(**kwargs)
            for i in res.get('Items', []):
                rows.append({
                    'email': i['email']['S'],
                    'name': i.get('name', {}).get('S', ''),
                    'created_at': int(i['created_at']['N']),
                })
            if 'LastEvaluatedKey' not in res:
                return rows
            kwargs['ExclusiveStartKey'] = res['LastEvaluatedKey']

    def delete_talk(self, slug):
        # Close it first so no new sign-up lands while the list is deleted.
        self.update_talk(slug, {'open': False})
        emails = [r['email'] for r in self.list_signups(slug)]
        for i in range(0, len(emails), 25):
            requests = [{'DeleteRequest': {'Key': {'talk': {'S': slug}, 'email': {'S': e}}}} for e in emails[i:i + 25]]
            while requests:
                res = self.db.batch_write_item(RequestItems={SIGNUPS_TABLE: requests})
                requests = res.get('UnprocessedItems', {}).get(SIGNUPS_TABLE, [])
                if requests:
                    time.sleep(0.5)
        self.delete_logo(slug)
        self.db.delete_item(TableName=TALKS_TABLE, Key={'slug': {'S': slug}})

    def get_logo(self, slug):
        """The picture's bytes, or None."""
        if not LOGOS_TABLE:
            return None
        item = self.db.get_item(TableName=LOGOS_TABLE, Key={'slug': {'S': slug}}).get('Item')
        return item['image']['B'] if item else None

    def set_logo(self, slug, image):
        self.db.put_item(TableName=LOGOS_TABLE, Item={'slug': {'S': slug}, 'image': {'B': image}})

    def delete_logo(self, slug):
        if LOGOS_TABLE:
            self.db.delete_item(TableName=LOGOS_TABLE, Key={'slug': {'S': slug}})


store = None  # created on first use; scripts/dev-api.py swaps in a local one


def get_store():
    global store
    if store is None:
        store = DynamoStore()
    return store

# ---------------------------------------------------------------- sign-in
# Same Google sign-in as infra/lifegrowth: Authorization: Bearer <ID token>
# issued to GOOGLE_CLIENT_ID. Who may host talks:
#   - owners: ALLOWED_EMAILS (Terraform), no table needed
#   - members: an invite in USERS_TABLE (the tools' life-tracker-users,
#     managed with infra/lifegrowth/manage_users.py) whose tools include
#     "talks". Same rules as the tools: the Google account ID is bound on
#     first sign-in, disabled/removed/signed-out accounts are refused with
#     signed_out so the page ends its session (#189). Fails closed.

GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', '').strip()
ALLOWED_EMAILS = {e.strip().lower() for e in os.environ.get('ALLOWED_EMAILS', '').split(',') if e.strip()}
USERS_TABLE = os.environ.get('USERS_TABLE', '').strip()
MEMBER_CACHE_S = 60
_members = {}   # email -> (item or None, fetched_at)
GOOGLE_CERTS_URL = 'https://www.googleapis.com/oauth2/v3/certs'   # Google's signing keys (JWKS)
GOOGLE_ISSUERS = ['accounts.google.com', 'https://accounts.google.com']
CLOCK_SKEW_S = 60
_google_keys = None    # jwt.PyJWKClient, made on first use
_verified_tokens = {}  # token -> identity {email, sub, exp, iat}, for the life of the warm container


def google_keys():
    global _google_keys
    if _google_keys is None:
        if jwt is None:
            raise RuntimeError('PyJWT missing')
        _google_keys = jwt.PyJWKClient(GOOGLE_CERTS_URL, cache_jwk_set=True, lifespan=3600, timeout=5)
    return _google_keys


def verify_google_token(token):
    """{email, sub, name, exp, iat} for a valid Google ID token, else None. Checked locally
    against Google's published keys, as in infra/lifegrowth (#189); raises
    (-> 503) only if the keys or PyJWT aren't available."""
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


# ---------------------------------------------------------------- calls (shared block)
# The same in infra/lifegrowth/lambda_function.py and infra/email-query/
# email_query.py (infra/lifegrowth/test_calls.py checks they match).
#
# For the owner's /requests page, to follow cost and growth:
#   - per tool: calls in total and by month (UTC), and the last one, on an
#     item of its own in the invite table ("tool:nutrition"; no email looks
#     like that). Nothing about who made them. AWS only counts per lambda,
#     and three tools share one.
#   - per person: when they last used a tool, on their invite. Not which one,
#     how often or what they did. Saved at most every LAST_USE_SAVE_S per
#     warm lambda, so a burst of saves writes it once. The privacy page says
#     this is kept; change both together. Owners need no invite, so theirs is
#     an item with only this field, which gives no access by itself.
# Refused calls aren't counted. A failure here never fails the request.

LAST_USE_SAVE_S = 300
_last_use_saved = {}   # email -> when it was last saved from here


def record_call(tool, user=None, now=None):
    if not USERS_TABLE:
        return
    now = int(time.time() if now is None else now)
    at, one = {'N': str(now)}, {'N': '1'}
    updates = [dict(
        Key={'email': {'S': f'tool:{tool}'}},
        UpdateExpression='SET last_call_at = :now, counted_from = if_not_exists(counted_from, :now) ADD calls :one, #month :one',
        ExpressionAttributeNames={'#month': time.strftime('calls_%Y_%m', time.gmtime(now))},
        ExpressionAttributeValues={':now': at, ':one': one})]
    if user and now - _last_use_saved.get(user['email'], 0) >= LAST_USE_SAVE_S:
        _last_use_saved[user['email']] = now
        # Never bring back the item of someone who was just removed.
        invited = {} if user['role'] == 'owner' else {'ConditionExpression': 'attribute_exists(email)'}
        updates.append(dict(Key={'email': {'S': user['email']}}, UpdateExpression='SET last_used_at = :now',
                            ExpressionAttributeValues={':now': at}, **invited))
    for update in updates:
        try:
            calls_db().update_item(TableName=USERS_TABLE, **update)
        except Exception as e:
            print(f'Call not counted: {type(e).__name__}')
# ---------------------------------------------------------------- end calls (shared block)


def calls_db():
    return get_store().db


def get_member(email):
    """The invite for an email (None if not invited), cached a minute. Raises on table errors."""
    now = time.time()
    hit = _members.get(email)
    if hit and now - hit[1] < MEMBER_CACHE_S:
        return hit[0]
    item = None
    if USERS_TABLE:
        res = get_store().db.get_item(TableName=USERS_TABLE, Key={'email': {'S': email}}, ConsistentRead=True)
        if 'Item' in res:
            raw = res['Item']
            item = {'sub': raw.get('sub', {}).get('S'), 'disabled': raw.get('disabled', {}).get('BOOL', False),
                    'tools': [t.get('S') for t in raw.get('tools', {}).get('L', [])],
                    'tokens_after': int(raw.get('tokens_after', {}).get('N', '0'))}
    _members[email] = (item, now)
    return item


def bind_member(email, sub):
    """Record the Google account ID on first sign-in (as the tools do). True if it's theirs."""
    try:
        get_store().db.update_item(
            TableName=USERS_TABLE, Key={'email': {'S': email}},
            UpdateExpression='SET #s = :s, bound_at = :t',
            ConditionExpression='attribute_exists(email) AND (attribute_not_exists(#s) OR #s = :s)',
            ExpressionAttributeNames={'#s': 'sub'},
            ExpressionAttributeValues={':s': {'S': sub}, ':t': {'S': time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())}},
        )
    except get_store().db.exceptions.ConditionalCheckFailedException:
        return False
    _members.pop(email, None)
    return True


def resolve_user(identity):
    """{email, sub, role} if they may host talks, else (status, message, end_session).
    A member without talks (never had it, or their access ended) also carries
    who they are as a fourth part: they may still take or delete their own data."""
    email, sub = identity['email'], identity['sub']
    if email in ALLOWED_EMAILS:
        return {'email': email, 'sub': sub, 'role': 'owner'}
    item = get_member(email)
    if not item or item['disabled']:
        return 403, 'This account is not allowed', True
    if item['sub'] != sub:
        if item['sub'] or not bind_member(email, sub):
            print('Sign-in refused: account ID does not match the invited one')
            return 403, 'This account is not allowed', True
    if identity.get('iat', 0) < item['tokens_after']:
        return 401, 'You were signed out. Sign in again.', True
    if 'talks' not in item['tools']:
        return 403, 'This account cannot use talks', False, {'email': email, 'sub': sub, 'role': 'member'}
    return {'email': email, 'sub': sub, 'role': 'member'}


def authenticate(event):
    """(user, None) if they may host talks, else (None, the refusal from resolve_user)."""
    if not GOOGLE_CLIENT_ID or not ALLOWED_EMAILS:
        print('Auth not configured: set GOOGLE_CLIENT_ID and ALLOWED_EMAILS')
        return None, (500, 'Sign-in is not configured', False)
    auth = (event.get('headers') or {}).get('authorization', '')
    if not auth.lower().startswith('bearer '):
        return None, (401, 'Sign in required', False)
    token = auth[7:].strip()
    now = time.time()
    if is_session_token(token):
        identity = verify_session(token)   # our own session token (see "tool session")
        if not identity:
            return None, (401, 'Sign-in expired or invalid', False)
    else:
        identity = _verified_tokens.get(token)
        if not identity or identity['exp'] <= now:
            try:
                identity = verify_google_token(token)
            except Exception as e:
                print(f'Token verification failed: {type(e).__name__}')
                return None, (503, 'Could not verify sign-in, try again', False)
            if not identity:
                return None, (401, 'Sign-in expired or invalid', False)
            for t, ident in list(_verified_tokens.items()):
                if ident['exp'] <= now:
                    del _verified_tokens[t]
            _verified_tokens[token] = identity
    try:
        user = resolve_user(identity)
    except Exception as e:
        print(f'User lookup failed: {type(e).__name__}')
        return None, (503, 'Could not check access, try again', False)
    if isinstance(user, tuple):
        return None, user
    try:
        event['_session_out'] = session_to_send(identity)
    except Exception as e:   # never fails the request: the page just keeps what it has
        print(f'Session not issued: {type(e).__name__}')
    return user, None


def hosts(user, talk):
    """Whether this person hosts the talk. Talks from before hosts belong to the owners."""
    return talk['host'] == user['sub'] if talk.get('host') else user['role'] == 'owner'


def host_active(talk):
    """Whether the talk's host can still use talks. Once their access ends the
    form stops taking emails: nobody should leave one for someone who can't
    look after the list. It opens again if they come back in time. Talks from
    before host_email count as active until their host next opens the tool."""
    email = talk.get('host_email')
    if not email or not USERS_TABLE or email in ALLOWED_EMAILS:
        return True
    item = get_member(email)
    return bool(item and not item['disabled'] and 'talks' in item['tools'])

# ---------------------------------------------------------------- helpers


def reply(status, body):
    # CORS headers come from API Gateway's cors_configuration.
    return {'statusCode': status, 'headers': {'Content-Type': 'application/json', 'Cache-Control': 'no-store'},
            'body': json.dumps(body)}


def read_json(event, limit=MAX_BODY_BYTES):
    body = event.get('body') or ''
    if event.get('isBase64Encoded'):
        try:
            body = base64.b64decode(body).decode('utf-8')
        except Exception:
            return None
    if len(body.encode('utf-8')) > limit:
        return None
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def clean_text(value, limit):
    if not isinstance(value, str):
        return ''
    return ' '.join(value.split())[:limit]


def image_type(data):
    """What the bytes really are, whatever the sender says; None if not allowed.
    No SVG: it can carry scripts."""
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def logo_url(slug):
    """The talk's logo as a data: address for an <img>, or None. The form must
    work without it, so a failure here only costs the picture."""
    try:
        image = get_store().get_logo(slug)
    except Exception as e:
        print(f'Logo not read: {type(e).__name__}')
        return None
    kind = image_type(image) if image else None
    return f'data:{kind};base64,{base64.b64encode(image).decode()}' if kind else None


def is_open(talk, now):
    return talk['open'] and talk['closes_at'] > now and talk['count'] < talk['cap']


_stored = {}


def stored_secret(name):
    """A signing secret from SSM: <name>_PARAM says where. Kept for as long as
    this copy of the lambda runs; Terraform changes SECRETS_VERSION with the
    secrets, which starts fresh copies. The local server and the tests set
    <name> itself instead. Raises if it can't be read, so nothing is ever
    signed or checked with an empty key."""
    if name not in _stored:
        value = os.environ.get(name, '')
        param = os.environ.get(f'{name}_PARAM', '')
        if not value and param:
            import boto3
            value = boto3.client('ssm').get_parameter(Name=param, WithDecryption=True)['Parameter']['Value']
        if not value:
            raise RuntimeError(f'{name} is not set')
        _stored[name] = value
    return _stored[name]


def make_ticket(slug, now):
    msg = f'{slug}|{now}'.encode()
    sig = hmac.new(stored_secret('TICKET_SECRET').encode(), msg, hashlib.sha256).hexdigest()[:32]
    return f'{now}.{sig}'


def ticket_ok(slug, ticket, now):
    if not isinstance(ticket, str) or '.' not in ticket:
        return False
    issued, _, sig = ticket.partition('.')
    if not issued.isdigit():
        return False
    expected = make_ticket(slug, int(issued)).partition('.')[2]
    age = now - int(issued)
    return hmac.compare_digest(sig, expected) and MIN_FILL_SECONDS <= age <= TICKET_MAX_AGE


def new_slug(title):
    base = re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:40].strip('-') or 'talk'
    suffix = ''.join(secrets.choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range(5))
    return f'{base}-{suffix}'


def bounded_int(value, default, low, high):
    if value is None or value == '':
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if low <= n <= high else None

# ---------------------------------------------------------------- their data
# Like the other tools: a host can take everything or delete everything, and
# still can after their access ends (privacy policy).

DELETE_CONFIRM = 'delete'


def own_talks(user):
    return sorted((t for t in get_store().list_talks() if hosts(user, t)), key=lambda t: t['created_at'], reverse=True)


def export_data(user):
    fields = ('title', 'slug', 'created_at', 'closes_at', 'open', 'cap')
    return {'talks': [{**{k: t[k] for k in fields},
                       'logo': logo_url(t['slug']),
                       'signups': sorted(get_store().list_signups(t['slug']), key=lambda s: s['created_at'])}
                      for t in own_talks(user)]}


def delete_all(user, data):
    """Every talk they host and its list. Safe to repeat if it stops partway."""
    if data.get('confirm') != DELETE_CONFIRM:
        return reply(400, {'error': f'Type "{DELETE_CONFIRM}" to confirm'})
    for talk in own_talks(user):
        get_store().delete_talk(talk['slug'])
    return reply(200, {'ok': True})


def after_access(event, method, params, user):
    """The answer for a member without talks: their own download or delete, or None."""
    if method == 'GET' and params.get('export'):
        data = export_data(user)
        if not data['talks']:
            return reply(404, {'error': 'Nothing is saved here for this account', 'no_access': True})
        return reply(200, data)
    if method == 'POST':
        data = read_json(event)
        if data and data.get('action') == 'delete_all_data':
            return delete_all(user, data)
    return None

# ---------------------------------------------------------------- routes


def handle_signup(event, method, params):
    try:
        stored_secret('TICKET_SECRET')
    except Exception as e:
        print(f'Ticket secret unavailable: {type(e).__name__}')
        return reply(500, {'error': 'Sign-ups are not configured'})
    now = int(time.time())

    if method == 'GET':
        slug = params.get('t', '')
        talk = get_store().get_talk(slug) if SLUG_RE.match(slug) else None
        if not talk:
            return reply(404, {'error': 'No talk at this link. Check the address on the slide.'})
        out = {'title': talk['title'], 'open': is_open(talk, now) and host_active(talk)}
        if out['open']:
            out['ticket'] = make_ticket(slug, now)
        logo = logo_url(slug)
        if logo:
            out['logo'] = logo
        return reply(200, out)

    if method != 'POST':
        return reply(405, {'error': 'Method not allowed'})
    data = read_json(event)
    if data is None:
        return reply(400, {'error': 'Bad request'})
    slug = data.get('t') if isinstance(data.get('t'), str) else ''
    if not SLUG_RE.match(slug):
        return reply(404, {'error': 'No talk at this link.'})
    if data.get('website'):
        return reply(200, {'ok': True})  # honeypot: look successful, store nothing
    if not ticket_ok(slug, data.get('ticket'), now):
        return reply(400, {'error': 'This form has expired or was sent too fast. Reload the page and try again.'})

    email = data.get('email') if isinstance(data.get('email'), str) else ''
    email = email.strip().lower()
    if len(email) > 254 or not EMAIL_RE.match(email):
        return reply(400, {'error': 'That email address doesn\'t look right.'})
    name = clean_text(data.get('name'), 100)

    talk = get_store().get_talk(slug)
    if not talk:
        return reply(404, {'error': 'No talk at this link.'})
    if not host_active(talk) or get_store().add_signup(slug, email, name, now) == 'refused':
        return reply(410, {'error': 'Sign-ups for this talk are closed.'})
    return reply(200, {'ok': True})  # added and duplicate look the same


def handle_talks(event, method, params):
    user, denied = authenticate(event)
    if denied:
        status, message, end_session = denied[:3]
        if len(denied) > 3:
            answer = after_access(event, method, params, denied[3])
            if answer:
                return answer
        # A signed-in member without talks gets no_access, so the page shows
        # "Request access" in place of the tool.
        body = {'error': message, 'signed_out': True} if end_session else {'error': message}
        if status == 403 and not end_session:
            body.update(no_access=True, can_export=True, can_delete=True)
        return reply(status, body)
    record_call('talks', user)
    now = int(time.time())
    db = get_store()

    def own_talk(slug):
        """The talk if this person hosts it; someone else's answers the same as none."""
        talk = db.get_talk(slug) if SLUG_RE.match(slug) else None
        return talk if talk and hosts(user, talk) else None

    if method == 'GET':
        if params.get('export'):
            return reply(200, export_data(user))
        slug = params.get('t')
        if slug:
            talk = own_talk(slug)
            if not talk:
                return reply(404, {'error': 'No such talk'})
            signups = sorted(db.list_signups(slug), key=lambda r: r['created_at'])
            return reply(200, {'talk': talk, 'signups': signups, 'logo': logo_url(slug), 'now': now})
        talks = own_talks(user)
        for t in talks:   # talks from before host_email, or a changed address
            if t.get('host') and t.get('host_email') != user['email']:
                db.update_talk(t['slug'], {'host_email': user['email']})
        return reply(200, {'talks': talks, 'now': now})

    if method != 'POST':
        return reply(405, {'error': 'Method not allowed'})
    data = read_json(event, MAX_TALKS_BODY_BYTES)
    if data is None:
        return reply(400, {'error': 'Bad request'})
    action = data.get('action')

    if action == 'delete_all_data':
        return delete_all(user, data)

    if action == 'create':
        title = clean_text(data.get('title'), 120)
        days = bounded_int(data.get('days'), DEFAULT_DAYS, 1, MAX_DAYS)
        cap = bounded_int(data.get('cap'), DEFAULT_CAP, 1, MAX_CAP)
        if not title:
            return reply(400, {'error': 'Give the talk a title'})
        if days is None or cap is None:
            return reply(400, {'error': f'Days must be 1-{MAX_DAYS}, cap 1-{MAX_CAP}'})
        for _ in range(5):
            talk = {'slug': new_slug(title), 'title': title, 'created_at': now,
                    'closes_at': now + days * 86400, 'open': True, 'cap': cap, 'count': 0,
                    'host': user['sub'], 'host_email': user['email']}
            if db.create_talk(talk):
                return reply(200, {'talk': talk})
        return reply(500, {'error': 'Could not pick a free link, try again'})

    slug = data.get('t') if isinstance(data.get('t'), str) else ''
    if not SLUG_RE.match(slug):
        return reply(400, {'error': 'Missing talk'})
    if not own_talk(slug):
        return reply(404, {'error': 'No such talk'})

    if action == 'update':
        fields = {}
        if 'open' in data:
            if not isinstance(data['open'], bool):
                return reply(400, {'error': 'open must be true or false'})
            fields['open'] = data['open']
        if data.get('days') is not None:
            days = bounded_int(data.get('days'), None, 1, MAX_DAYS)
            if days is None:
                return reply(400, {'error': f'Days must be 1-{MAX_DAYS}'})
            fields['closes_at'] = now + days * 86400  # counted from now
        if data.get('cap') is not None:
            cap = bounded_int(data.get('cap'), None, 1, MAX_CAP)
            if cap is None:
                return reply(400, {'error': f'Cap must be 1-{MAX_CAP}'})
            fields['cap'] = cap
        if not fields:
            return reply(400, {'error': 'Nothing to change'})
        if not db.update_talk(slug, fields):
            return reply(404, {'error': 'No such talk'})
        return reply(200, {'talk': db.get_talk(slug)})

    if action == 'logo':
        if not data.get('image'):
            db.delete_logo(slug)
            return reply(200, {'logo': None})
        try:
            image = base64.b64decode(data['image'], validate=True)
        except (TypeError, ValueError):
            image = b''
        if len(image) > MAX_LOGO_BYTES:
            return reply(400, {'error': f'That picture is too big. The most is {MAX_LOGO_BYTES // 1024} KB.'})
        if not image_type(image):
            return reply(400, {'error': 'Use a PNG, JPEG or WebP picture'})
        db.set_logo(slug, image)
        return reply(200, {'logo': logo_url(slug)})

    if action == 'delete':
        db.delete_talk(slug)
        return reply(200, {'ok': True})

    return reply(400, {'error': 'Unknown action'})


def lambda_handler(event, context):
    http = (event.get('requestContext') or {}).get('http') or {}
    method = http.get('method', '')
    path = (event.get('rawPath') or '').rstrip('/')
    params = event.get('queryStringParameters') or {}
    if method == 'OPTIONS':
        return {'statusCode': 204, 'body': ''}
    try:
        if path.endswith('/signup'):
            record_call('talks')   # the public form: no person, just a call
            return handle_signup(event, method, params)
        if path.endswith('/talks'):
            return with_session(handle_talks(event, method, params), event)
        return reply(404, {'error': 'Not found'})
    except Exception as e:
        # The type only: request bodies hold email addresses.
        print(f'Unhandled error: {type(e).__name__}')
        return reply(500, {'error': 'Something went wrong, try again'})
