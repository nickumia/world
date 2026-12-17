"""Email sign-ups for talks: people at a talk leave their email so the
materials can be sent to them afterwards. Each talk has its own list.

Two routes (HTTP API, payload format 2.0):

  /signup   public, no sign-in
    GET  ?t=<slug>          -> {title, open, ticket}
    POST {t, email, name?, ticket, website}  -> {ok: true}

  /talks    Google sign-in (same as the other tools), owner only
    GET                     -> {talks: [...]}
    GET  ?t=<slug>          -> {talk, signups: [...]}
    POST {action: "create", title, days?, cap?}
    POST {action: "update", t, open?, days?}
    POST {action: "delete", t}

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
TICKET_SECRET = os.environ.get('TICKET_SECRET', '').encode()

MIN_FILL_SECONDS = 3
TICKET_MAX_AGE = 4 * 3600
MAX_BODY_BYTES = 2048
DEFAULT_DAYS, MAX_DAYS = 7, 60
DEFAULT_CAP, MAX_CAP = 500, 5000
EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$')
SLUG_RE = re.compile(r'^[a-z0-9-]{3,64}$')

# ---------------------------------------------------------------- storage


class DynamoStore:
    """Two tables: talks (pk slug) and signups (pk talk, sk email)."""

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
            values[':' + k] = {'BOOL': v} if isinstance(v, bool) else {'N': str(v)}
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
        self.db.delete_item(TableName=TALKS_TABLE, Key={'slug': {'S': slug}})


store = None  # created on first use; scripts/dev-api.py swaps in a local one


def get_store():
    global store
    if store is None:
        store = DynamoStore()
    return store

# ---------------------------------------------------------------- sign-in
# Same Google sign-in as infra/lifegrowth: Authorization: Bearer <ID token>
# for one of ALLOWED_EMAILS, issued to GOOGLE_CLIENT_ID. Fails closed.

GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', '').strip()
ALLOWED_EMAILS = {e.strip().lower() for e in os.environ.get('ALLOWED_EMAILS', '').split(',') if e.strip()}
GOOGLE_CERTS_URL = 'https://www.googleapis.com/oauth2/v3/certs'   # Google's signing keys (JWKS)
GOOGLE_ISSUERS = ['accounts.google.com', 'https://accounts.google.com']
CLOCK_SKEW_S = 60
_google_keys = None    # jwt.PyJWKClient, made on first use
_verified_tokens = {}  # token -> (email, exp), for the life of the warm container


def google_keys():
    global _google_keys
    if _google_keys is None:
        if jwt is None:
            raise RuntimeError('PyJWT missing')
        _google_keys = jwt.PyJWKClient(GOOGLE_CERTS_URL, cache_jwk_set=True, lifespan=3600, timeout=5)
    return _google_keys


def verify_google_token(token):
    """(email, exp) for a valid Google ID token, else None. Checked locally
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
    return claims['email'].lower(), int(claims['exp'])


def authenticate(event):
    """None if allowed, else (status, message)."""
    if not GOOGLE_CLIENT_ID or not ALLOWED_EMAILS:
        print('Auth not configured: set GOOGLE_CLIENT_ID and ALLOWED_EMAILS')
        return 500, 'Sign-in is not configured'
    auth = (event.get('headers') or {}).get('authorization', '')
    if not auth.lower().startswith('bearer '):
        return 401, 'Sign in required'
    token = auth[7:].strip()
    now = time.time()
    cached = _verified_tokens.get(token)
    if cached and cached[1] > now:
        email = cached[0]
    else:
        try:
            result = verify_google_token(token)
        except Exception as e:
            print(f'Token verification failed: {type(e).__name__}')
            return 503, 'Could not verify sign-in, try again'
        if not result:
            return 401, 'Sign-in expired or invalid'
        email = result[0]
        for t, (_, exp) in list(_verified_tokens.items()):
            if exp <= now:
                del _verified_tokens[t]
        _verified_tokens[token] = result
    if email not in ALLOWED_EMAILS:
        return 403, 'This account is not allowed'
    return None

# ---------------------------------------------------------------- helpers


def reply(status, body):
    # CORS headers come from API Gateway's cors_configuration.
    return {'statusCode': status, 'headers': {'Content-Type': 'application/json', 'Cache-Control': 'no-store'},
            'body': json.dumps(body)}


def read_json(event):
    body = event.get('body') or ''
    if event.get('isBase64Encoded'):
        try:
            body = base64.b64decode(body).decode('utf-8')
        except Exception:
            return None
    if len(body.encode('utf-8')) > MAX_BODY_BYTES:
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


def is_open(talk, now):
    return talk['open'] and talk['closes_at'] > now and talk['count'] < talk['cap']


def make_ticket(slug, now):
    msg = f'{slug}|{now}'.encode()
    sig = hmac.new(TICKET_SECRET, msg, hashlib.sha256).hexdigest()[:32]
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

# ---------------------------------------------------------------- routes


def handle_signup(event, method, params):
    if not TICKET_SECRET:
        print('TICKET_SECRET is not set')
        return reply(500, {'error': 'Sign-ups are not configured'})
    now = int(time.time())

    if method == 'GET':
        slug = params.get('t', '')
        talk = get_store().get_talk(slug) if SLUG_RE.match(slug) else None
        if not talk:
            return reply(404, {'error': 'No talk at this link. Check the address on the slide.'})
        out = {'title': talk['title'], 'open': is_open(talk, now)}
        if out['open']:
            out['ticket'] = make_ticket(slug, now)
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

    result = get_store().add_signup(slug, email, name, now)
    if result == 'refused':
        talk = get_store().get_talk(slug)
        if not talk:
            return reply(404, {'error': 'No talk at this link.'})
        return reply(410, {'error': 'Sign-ups for this talk are closed.'})
    return reply(200, {'ok': True})  # added and duplicate look the same


def handle_talks(event, method, params):
    denied = authenticate(event)
    if denied:
        return reply(denied[0], {'error': denied[1]})
    now = int(time.time())
    db = get_store()

    if method == 'GET':
        slug = params.get('t')
        if slug:
            talk = db.get_talk(slug) if SLUG_RE.match(slug) else None
            if not talk:
                return reply(404, {'error': 'No such talk'})
            signups = sorted(db.list_signups(slug), key=lambda r: r['created_at'])
            return reply(200, {'talk': talk, 'signups': signups, 'now': now})
        talks = sorted(db.list_talks(), key=lambda t: t['created_at'], reverse=True)
        return reply(200, {'talks': talks, 'now': now})

    if method != 'POST':
        return reply(405, {'error': 'Method not allowed'})
    data = read_json(event)
    if data is None:
        return reply(400, {'error': 'Bad request'})
    action = data.get('action')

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
                    'closes_at': now + days * 86400, 'open': True, 'cap': cap, 'count': 0}
            if db.create_talk(talk):
                return reply(200, {'talk': talk})
        return reply(500, {'error': 'Could not pick a free link, try again'})

    slug = data.get('t') if isinstance(data.get('t'), str) else ''
    if not SLUG_RE.match(slug):
        return reply(400, {'error': 'Missing talk'})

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

    if action == 'delete':
        if not db.get_talk(slug):
            return reply(404, {'error': 'No such talk'})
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
            return handle_signup(event, method, params)
        if path.endswith('/talks'):
            return handle_talks(event, method, params)
        return reply(404, {'error': 'Not found'})
    except Exception as e:
        # The type only: request bodies hold email addresses.
        print(f'Unhandled error: {type(e).__name__}')
        return reply(500, {'error': 'Something went wrong, try again'})
