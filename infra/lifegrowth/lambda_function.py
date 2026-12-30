import hashlib
import json
import boto3
import os
import secrets
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from botocore.exceptions import ClientError

try:
    import jwt   # PyJWT + cryptography, from the deps layer (requirements.txt, build_layer.sh)
except ImportError:   # layer missing, or local dev without it: sign-in answers 503, nothing else breaks
    jwt = None
    print('PyJWT not found: sign-in checks will fail until the deps layer is attached')

def utcnow():
    """Naive UTC now (same ISO format as before; datetime.utcnow() is deprecated)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Logged once per cold start, to check the runtime's SDK after a deploy.
print(f"boto3 {boto3.__version__}")

# Initialize S3 client
s3 = boto3.client('s3')
BUCKET_NAME = os.environ.get('S3_BUCKET_NAME')
DATA_FILE = 'life_tracker_data.json'
DEBUG = os.environ.get('DEBUG', 'false').lower() == 'true'
# The life tracker (/tracker) is archived: its data stays readable, but new
# entries are refused unless Terraform sets tracker_accepts_entries = true.
TRACKER_ACCEPTS_ENTRIES = os.environ.get('TRACKER_ACCEPTS_ENTRIES', 'false').lower() == 'true'

# Google sign-in. Every non-OPTIONS request must carry
#   Authorization: Bearer <Google ID token>
# issued to GOOGLE_CLIENT_ID. Who may use what:
#   - OWNER_EMAILS (comma separated; set from Terraform's allowed_emails):
#     owners, every tool. No table entry needed, so owners can't be locked
#     out by a table problem.
#   - USERS_TABLE (DynamoDB, key = lowercased email): invited members. An item
#     lists the tools they may use; their Google account ID (`sub`) is bound
#     on first sign-in, and a different account with that email is refused.
# A member can only reach a tool that is also in MULTI_USER_TOOLS, i.e. one
# that keeps each person's data separate. Until a tool is converted, it stays
# owner-only even if a member's item lists it, so nobody can see an owner's
# data by accident. Anything unset or unreachable fails closed.
GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', '').strip()
OWNER_EMAILS = {e.strip().lower() for e in (os.environ.get('OWNER_EMAILS') or os.environ.get('ALLOWED_EMAILS', '')).split(',') if e.strip()}
USERS_TABLE = os.environ.get('USERS_TABLE', '').strip()
TOOLS = ('nutrition', 'checklist', 'fitness', 'energy', 'tracker')
MULTI_USER_TOOLS = frozenset({'nutrition', 'checklist', 'fitness'})   # each person's data in its own file (#186)
GOOGLE_CERTS_URL = 'https://www.googleapis.com/oauth2/v3/certs'   # Google's signing keys (JWKS)
GOOGLE_ISSUERS = ['accounts.google.com', 'https://accounts.google.com']
CLOCK_SKEW_S = 60   # leeway for Google's clock vs ours (exp and iat)
_google_keys = None   # jwt.PyJWKClient, made on first use (see google_keys)
_verified_tokens = {}  # token -> identity dict (with exp); lives as long as the warm container
_members = {}          # email -> (item or None, fetched_at); short cache to spare the table
MEMBER_CACHE_S = 60
_users_table = None

# Per-person limit (#196). API Gateway's stage throttle is one limit shared
# by everyone; this gives each signed-in person their own budget inside it:
# PERSON_BURST requests at once, refilled at PERSON_RATE per second. Over
# budget answers 429 with retry_after, and the pages wait that long before
# sending again (authFetch in web/tracker/render.ts), so a runaway tab slows
# itself down instead of using up the shared limit. Counted per warm lambda,
# so with N lambdas running at once a person gets at most N budgets; the
# stage limit keeps N small.
PERSON_RATE = float(os.environ.get('PERSON_RATE') or 1)
PERSON_BURST = float(os.environ.get('PERSON_BURST') or 10)
_buckets = {}   # email -> (requests left, time.monotonic() of last update)


def take_request(email, now=None):
    """Spend one of this person's requests: 0 if allowed, else seconds to wait."""
    now = time.monotonic() if now is None else now
    left, at = _buckets.get(email, (PERSON_BURST, now))
    left = min(PERSON_BURST, left + (now - at) * PERSON_RATE)
    if left >= 1:
        _buckets[email] = (left - 1, now)
        return 0
    _buckets[email] = (left, now)
    return (1 - left) / PERSON_RATE


def users_table():
    global _users_table
    if _users_table is None and USERS_TABLE:
        _users_table = boto3.resource('dynamodb').Table(USERS_TABLE)
    return _users_table


def google_keys():
    """Google's keys, kept an hour; a token signed with a key it hasn't seen
    (Google rotates them) makes it fetch them again."""
    global _google_keys
    if _google_keys is None:
        if jwt is None:
            raise RuntimeError('PyJWT missing')
        _google_keys = jwt.PyJWKClient(GOOGLE_CERTS_URL, cache_jwk_set=True, lifespan=3600, timeout=5)
    return _google_keys


def verify_google_token(token):
    """Return {email, sub, name, exp, iat} for a valid Google ID token, or None.

    Checked here with Google's published keys, no call to Google per token
    (#189): RS256 signature, audience, issuer, expiry, then a verified email.
    Raises only if Google's keys can't be fetched (the caller answers 503).
    """
    keys = google_keys()   # raises (-> 503) if PyJWT is missing
    try:
        key = keys.get_signing_key_from_jwt(token)
        claims = jwt.decode(token, key.key, algorithms=['RS256'], audience=GOOGLE_CLIENT_ID, issuer=GOOGLE_ISSUERS,
                            leeway=CLOCK_SKEW_S, options={'require': ['exp', 'iat', 'iss', 'aud', 'sub']})
    except jwt.PyJWKClientConnectionError:
        raise
    except jwt.PyJWTError:   # malformed, unknown key, bad signature, wrong audience/issuer, expired
        return None
    if claims.get('email_verified') not in (True, 'true'):
        return None
    sub, email = claims.get('sub'), claims.get('email')
    if not isinstance(sub, str) or not isinstance(email, str) or not sub or not email:
        return None
    return {'email': email.lower(), 'sub': sub, 'name': str(claims.get('name') or ''),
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


_calls_db = None


def calls_db():
    global _calls_db
    if _calls_db is None:
        _calls_db = boto3.client('dynamodb')
    return _calls_db


def get_member(email):
    """The member item for an email (None if not invited). Raises on table errors."""
    now = time.time()
    hit = _members.get(email)
    if hit and now - hit[1] < MEMBER_CACHE_S:
        return hit[0]
    table = users_table()
    if table is None:
        item = None
    else:
        item = table.get_item(Key={'email': email}, ConsistentRead=True).get('Item')
    _members[email] = (item, now)
    return item


def bind_member(email, sub):
    """Record the Google account ID on a member's first sign-in. True if it's theirs."""
    try:
        users_table().update_item(
            Key={'email': email},
            UpdateExpression='SET #s = :s, bound_at = :t',
            ConditionExpression='attribute_exists(email) AND (attribute_not_exists(#s) OR #s = :s)',
            ExpressionAttributeNames={'#s': 'sub'},
            ExpressionAttributeValues={':s': sub, ':t': utcnow().isoformat()},
        )
    except ClientError as e:
        if e.response.get('Error', {}).get('Code') == 'ConditionalCheckFailedException':
            return False
        raise
    _members.pop(email, None)
    return True


def resolve_user(identity):
    """Turn a verified identity into a user dict, or (status, message, end_session)
    if refused. end_session: the account itself is refused (not invited,
    disabled, removed, signed out), so the page drops its sign-in and its
    on-device copy of the data rather than just showing an error."""
    email, sub = identity['email'], identity['sub']
    if email in OWNER_EMAILS:
        return {'email': email, 'sub': sub, 'name': identity.get('name', ''), 'role': 'owner', 'tools': list(TOOLS)}
    item = get_member(email)
    if not item or item.get('disabled'):
        return 403, 'This account is not allowed', True
    if item.get('sub') != sub:
        if item.get('sub') or not bind_member(email, sub):
            print('Sign-in refused: account ID does not match the invited one')
            return 403, 'This account is not allowed', True
    # `manage_users.py signout` sets tokens_after: tokens issued before it
    # are refused, so every open page has to sign in again (#189).
    if identity.get('iat', 0) < int(item.get('tokens_after') or 0):
        return 401, 'You were signed out. Sign in again.', True
    tools = [t for t in (item.get('tools') or []) if t in TOOLS]
    return {'email': email, 'sub': sub, 'name': item.get('name') or identity.get('name', ''), 'role': 'member', 'tools': tools}


def authenticate(event):
    """Return (user, None) if signed in and known, else (None, (status_code, message, end_session))."""
    if not GOOGLE_CLIENT_ID or not OWNER_EMAILS:
        print('Auth not configured: set GOOGLE_CLIENT_ID and OWNER_EMAILS')
        return None, (500, 'Sign-in is not configured', False)

    headers = {k.lower(): v for k, v in (event.get('headers') or {}).items()}
    auth = headers.get('authorization', '')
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
                print(f"Token verification failed: {type(e).__name__}")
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
        print(f"User lookup failed: {type(e).__name__}")
        return None, (503, 'Could not check access, try again', False)
    if isinstance(user, tuple):
        return None, user
    try:
        event['_session_out'] = session_to_send(identity)
    except Exception as e:   # never fails the request: the page just keeps what it has
        print(f"Session not issued: {type(e).__name__}")
    return user, None


def tool_for_path(path):
    """Which tool a request path belongs to (/tracker is everything else)."""
    path = (path or '').rstrip('/')
    for tool in ('nutrition', 'checklist', 'fitness', 'energy'):
        if path.endswith('/' + tool):
            return tool
    return 'tracker'


# Someone whose access ended (a plan dropped or cancelled) keeps their data
# (privacy policy: it stays until they delete it), and can still download
# their own file from these tools or delete it for good. Nothing else is open
# to them: no reads of the page, no saves. /talks does the same for its
# lists (infra/email-query).
EXPORT_AFTER_ACCESS = ('nutrition', 'checklist', 'fitness')


def export_after_access(tool, user, headers):
    key, clean = {'nutrition': (user_doc_key, lambda raw: _normalize(raw, user)),
                  'checklist': (checklist_key, _checklist_doc),
                  'fitness': (fitness_key, _fitness_doc)}[tool]
    raw, _ = _read(key(user))
    if raw is None:
        return {'statusCode': 404, 'headers': headers,
                'body': json.dumps({'error': 'Nothing is saved here for this account', 'no_access': True})}
    return {'statusCode': 200, 'headers': headers, 'body': json.dumps(clean(raw))}


def wants_delete_all(event):
    if event.get('httpMethod') != 'POST':
        return False
    try:
        body = json.loads(event.get('body') or '{}')
    except json.JSONDecodeError:
        return False
    return isinstance(body, dict) and body.get('action') == 'delete_all_data'


def delete_after_access(tool, event, user, headers):
    """The tool's own "delete all my data", without the page data in the answer."""
    handle = {'nutrition': handle_nutrition, 'checklist': handle_checklist, 'fitness': handle_fitness}[tool]
    res = handle(event, headers, user)
    return {**res, 'body': json.dumps({'ok': True})} if res['statusCode'] == 200 else res


def can_use(user, tool):
    if user['role'] == 'owner':
        return True
    return tool in user['tools'] and tool in MULTI_USER_TOOLS

def debug_log(message):
    """Print message only if DEBUG is enabled"""
    if DEBUG:
        print(message)

def normalize_labels_in_data(data, data_type):
    """Normalize labels in data to ensure consistency"""
    if not isinstance(data, dict):
        return data
        
    normalized = data.copy()
    
    # Normalize context_tags for interactions
    if data_type == 'interactions' and 'context_tags' in normalized:
        if isinstance(normalized['context_tags'], list):
            normalized['context_tags'] = [normalize_tag_label(tag) for tag in normalized['context_tags']]
    
    # Normalize category for value_statements
    if data_type == 'value_statements' and 'category' in normalized:
        if isinstance(normalized['category'], list):
            normalized['category'] = [normalize_tag_label(cat) for cat in normalized['category']]
        elif isinstance(normalized['category'], str):
            normalized['category'] = normalize_tag_label(normalized['category'])
    
    return normalized

def normalize_tag_label(label):
    """Normalize a single tag label: lowercase, strip whitespace, replace spaces with dashes"""
    if not isinstance(label, str):
        return str(label).lower().strip().replace(' ', '-').replace('--', '-')
    return label.lower().strip().replace(' ', '-').replace('--', '-')

def lambda_handler(event, context):
    """
    AWS Lambda function to handle life tracker data operations
    Supports POST requests to add new data and GET requests to retrieve data
    """
    return with_origin(with_session(handle_request(event, context), event), event)


# The sites whose pages may read this API's answers in a browser
# (var.cors_origins). Sign-in is a header, never a cookie, so another site
# couldn't act as someone anyway; this is a second lock on the same door.
CORS_ORIGINS = [o for o in os.environ.get('CORS_ORIGINS', 'https://setsunaya.com').split(',') if o]


def with_origin(response, event):
    """Name the calling site if it's allowed, or else the first allowed one,
    which makes the browser keep the answer from the page that asked."""
    sent = {k.lower(): v for k, v in (event.get('headers') or {}).items()}.get('origin')
    response['headers'] = {**(response.get('headers') or {}), 'Vary': 'Origin',
                           'Access-Control-Allow-Origin': sent if sent in CORS_ORIGINS else CORS_ORIGINS[0]}
    return response


def handle_request(event, context):

    try:
        # Standard CORS headers for all responses
        headers = {
            # Access-Control-Allow-Origin is added by with_origin.
            'Access-Control-Allow-Headers': 'Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent',
            'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
            # Lets the pages read the session token (see "tool session").
            'Access-Control-Expose-Headers': SESSION_HEADER,
            'Content-Type': 'application/json'
        }

        if event['httpMethod'] == 'OPTIONS':
            return {'statusCode': 200, 'headers': headers, 'body': ''}

        user, denied = authenticate(event)
        if denied:
            status, message, end_session = denied
            body = {'error': message, 'signed_out': True} if end_session else {'error': message}
            return {'statusCode': status, 'headers': headers, 'body': json.dumps(body)}

        wait = take_request(user['email'])
        if wait:
            print('Per-person limit reached')   # no email: logs hold no personal data
            retry = max(1, int(wait + 0.999))
            return {'statusCode': 429, 'headers': {**headers, 'Retry-After': str(retry)},
                    'body': json.dumps({'error': 'Too many requests. Wait a moment and try again.', 'retry_after': retry})}

        # /nutrition, /checklist, /fitness and /energy are separate tools sharing this lambda
        # and its sign-in; /tracker is everything else. Each is checked against
        # what this user may use before anything is read.
        tool = tool_for_path(event.get('resource') or event.get('path'))
        if not can_use(user, tool):
            if (tool in EXPORT_AFTER_ACCESS and event.get('httpMethod') == 'GET'
                    and (event.get('queryStringParameters') or {}).get('export')):
                return export_after_access(tool, user, headers)
            if tool in EXPORT_AFTER_ACCESS and wants_delete_all(event):
                return delete_after_access(tool, event, user, headers)
            # no_access tells the page to show "Request access" in place of the tool.
            return {'statusCode': 403, 'headers': headers,
                    'body': json.dumps({'error': 'This account cannot use this tool', 'no_access': True,
                                        'can_export': tool in EXPORT_AFTER_ACCESS,
                                        'can_delete': tool in EXPORT_AFTER_ACCESS})}
        record_call(tool, user)
        if tool == 'nutrition':
            return handle_nutrition(event, headers, user)
        if tool == 'checklist':
            return handle_checklist(event, headers, user)
        if tool == 'fitness':
            return handle_fitness(event, headers, user)
        if tool == 'energy':
            return handle_energy(event, headers)

        # Handle POST requests
        if event['httpMethod'] == 'POST':
            if not TRACKER_ACCEPTS_ENTRIES:
                return {'statusCode': 403, 'headers': headers,
                        'body': json.dumps({'error': 'The life tracker is archived; new entries are turned off.'})}
            # AWS Lambda body parsing
            try:
                body = json.loads(event['body'])
            except json.JSONDecodeError:
                body = {}

            data_type = body.get('type')
            data = body.get('data')

            if not data_type or not data:
                return {
                    'statusCode': 400,
                    'headers': headers,
                    'body': json.dumps({'error': 'Missing type or data'})
                }

            # Validate data type
            valid_types = ['interactions', 'value_statements', 'decisions']
            if data_type not in valid_types:
                return {
                    'statusCode': 400,
                    'headers': headers,
                    'body': json.dumps({'error': f'Invalid data type. Must be one of: {valid_types}'})
                }

            # Normalize labels in the data
            normalized_data = normalize_labels_in_data(data, data_type)
            
            # Validate normalized data
            validation_error = validate_data(data_type, normalized_data)
            if validation_error:
                return {
                    'statusCode': 400,
                    'headers': headers,
                    'body': json.dumps({'error': validation_error})
                }

            # Add timestamp
            normalized_data['created_at'] = utcnow().isoformat()

            # Save to S3
            try:
                debug_log(f"Attempting to save data for type: {data_type}")
                debug_log(f"BUCKET_NAME environment variable: {BUCKET_NAME}")
                existing_data = get_existing_data()
                if data_type not in existing_data:
                    existing_data[data_type] = []
                existing_data[data_type].append(normalized_data)
                save_data_to_s3(existing_data)
                debug_log("Successfully saved data to S3")

                return {
                    'statusCode': 200,
                    'headers': headers,
                    'body': json.dumps({
                        'message': 'Data saved successfully',
                        'id': data.get(f'{data_type[:-1]}_id') or data.get('selection_id') or data.get('value_id')
                    })
                }

            except Exception as e:
                print(f"Error saving data: {type(e).__name__}")
                debug_log(f"Error type: {type(e).__name__}")
                if DEBUG:
                    import traceback
                    print(f"Full traceback: {traceback.format_exc()}")
                return {
                    'statusCode': 500,
                    'headers': headers,
                    'body': json.dumps({'error': f'Failed to save data: {str(e)}'})
                }
        elif event['httpMethod'] == 'GET':
            return handle_get_request(event, headers)
        else:
            return {
                'statusCode': 405,
                'headers': headers,
                'body': json.dumps({'error': 'Method not allowed'})
            }

    except Exception as e:
        print(f"Error: {type(e).__name__}")
        return {
            'statusCode': 500,
            'headers': {'Content-Type': 'application/json'},
            'body': json.dumps({'error': 'Internal server error'})
        }

# ---------------------------------------------------------------------------
# Nutrition checklist (/nutrition)
#
# Two files in the private bucket:
#   nutrition_knowledge.json  items, targets and reference notes. Generated from
#                             content/nutrition/ in the repo and uploaded by CI
#                             on deploy; read-only here.
#   nutrition_data.json       personal: what was logged each day, plus a
#                             private profile (body weight for per-lb targets,
#                             phase: maintain | growth for phased targets).
# Log entries snapshot the item's nutrients, so editing an item in the repo
# later doesn't rewrite history.
# ---------------------------------------------------------------------------
import re

KNOWLEDGE_FILE = 'nutrition_knowledge.json'
NUTRITION_FILE = 'nutrition_data.json'
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def _get_json(key, default):
    try:
        response = s3.get_object(Bucket=BUCKET_NAME, Key=key)
        return json.loads(response['Body'].read().decode('utf-8'))
    except ClientError as e:
        if e.response['Error']['Code'] != 'NoSuchKey':
            raise
        return default


# Every nutrient a person can track (the build sends its own list; this is
# the fallback for an older knowledge file).
TRACKABLE = ('protein_g', 'calcium_mg', 'sodium_mg', 'potassium_mg', 'oxalate_mg', 'omega3_mg', 'vitamin_c_mg',
             'b12_mcg', 'sugar_g', 'magnesium_mg', 'fiber_g', 'fat_g', 'saturated_fat_g', 'unsaturated_fat_g', 'trans_fat_g',
             'calories_kcal', 'fluid_oz')


def get_knowledge():
    k = _get_json(KNOWLEDGE_FILE, {})
    targets = k.get('targets', {})
    # A knowledge file from before presets gave protein one range per phase
    # (maintain / growth): read it as the maintain range until the new one lands.
    for key, t in list(targets.items()):
        if isinstance(t, dict) and isinstance(t.get('maintain'), dict) and not any(b in t for b in TARGET_BOUNDS):
            targets[key] = {'notes': t.get('notes', ''), **t['maintain']}
    if 'modules' not in k and 'oxalate_mg' in targets:   # old file: the stones checks were plain targets
        k['modules'] = {'stones': {'label': 'Kidney stones', 'about': '', 'targets': {x: targets.pop(x) for x in ('oxalate_mg', 'ca_ox_ratio') if x in targets}}}
    presets = k.get('presets') if isinstance(k.get('presets'), dict) else {}
    return {'items': k.get('items', []), 'targets': targets, 'reference': k.get('reference', ''), 'knowledge': k.get('knowledge', ''),
            'modules': k.get('modules') or {}, 'bases': presets.get('bases') or {}, 'goals': presets.get('goals') or {},
            'untracked': k.get('untracked') or [], 'trackable': k.get('trackable') or list(TRACKABLE)}


# Each person's log is its own object, keyed by their Google account ID:
#   users/<sub>/nutrition.json   {version, days, profile, settings, foods, metadata}
# Nothing from the request picks the key, so nobody can name someone else's
# file. The pre-#186 single file (NUTRITION_FILE) is copied to the owner's
# object the first time an owner opens /nutrition, and left as it was.
# settings: {preset: {base, goals: [...]} | absent,  the starting point:
#              a base (man / woman, or none for the general numbers) and goals
#            targets: {key: {min/max or min_per_lb/max_per_lb}}  the person's
#              own targets, on top of everything else ({} = no target)
#            modules: {name: bool}   switched on/off by hand (else: the goals')
#            tracking: {key: bool}   nutrients switched on/off by hand
#            ui: {chart, order, past_meals, onboarded, weight_unit, fluid_unit, wake,
#                 sleep, sitting_min}  page settings (see _clean_ui)}
# What a person sees is worked out in layers (effective_settings):
#   general targets -> base -> modules that are on -> goals -> own targets.
# "Reset to preset" clears targets, modules and tracking.
# Saves are conditional on the ETag read ("only if unchanged"); a clash
# re-reads, re-applies the action and tries again.
USER_KEY_RE = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
SAVE_ATTEMPTS = 3   # the first try + 2 retries
TARGET_BOUNDS = ('min', 'max', 'min_per_lb', 'max_per_lb')
ABS_BOUNDS, PER_LB_BOUNDS = ('min', 'max'), ('min_per_lb', 'max_per_lb')
DOC_VERSION = 5


class SaveConflict(Exception):
    pass


def user_doc_key(user):
    sub = str(user.get('sub', ''))
    if not USER_KEY_RE.match(sub):
        raise RuntimeError('Bad account id')   # a server problem, not bad input
    return f"users/{sub}/nutrition.json"


def _blank_doc(user):
    # New people start with no favorites: they search and star what they eat.
    return {'version': DOC_VERSION, 'days': {}, 'profile': {}, 'settings': {'targets': {}, 'modules': {}, 'tracking': {}, 'ui': {}},
            'foods': {'favorites': [], 'custom': {}}, 'metadata': {'created_at': utcnow().isoformat()}}


def _dict(v):
    return v if isinstance(v, dict) else {}


def _normalize(doc, user):
    # Only known keys survive (older files had items and other leftovers).
    settings = _dict(doc.get('settings'))
    modules = {k: v for k, v in _dict(settings.get('modules')).items() if isinstance(v, bool)}
    if not isinstance(doc.get('version'), int) or doc['version'] < 4:
        # Before presets, modules held each person's state, not a choice:
        # stones was on for owners and off for everyone else. Keep the owner's
        # on (their page stays the same); "off" was only ever the default.
        modules = {k: v for k, v in modules.items() if v}
        if user['role'] == 'owner' and 'stones' not in _dict(settings.get('modules')):
            modules['stones'] = True
    out = {
        'version': DOC_VERSION,
        'days': _dict(doc.get('days')),
        'profile': _dict(doc.get('profile')),
        'settings': {
            'targets': {k: v for k, v in _dict(settings.get('targets')).items() if isinstance(v, dict)},
            'modules': modules,
            'tracking': {k: v for k, v in _dict(settings.get('tracking')).items() if isinstance(v, bool)},
            'ui': _clean_ui(settings.get('ui')),
        },
        'foods': _read_foods(doc.get('foods')),
        'metadata': _dict(doc.get('metadata')),
    }
    preset = settings.get('preset')
    if isinstance(preset, dict):
        out['settings']['preset'] = {'base': preset.get('base') if isinstance(preset.get('base'), str) else None,
                                     'goals': [g for g in preset.get('goals') or [] if isinstance(g, str)]}
    return out


# ---- Foods (#191): each person's favorites and own foods
# foods: {favorites: [item ids] | None, custom: {id: food}}
#   favorites  what Today lists to tap; search finds everything else. None =
#              never changed: every shared (plan.yaml) food that isn't
#              archived, which is what Today listed before favorites, so files
#              from before #191 look the same. The first change saves the list.
#   custom     the person's own foods: made on My Plan (my-...), or copied
#              from the USDA catalog the first time one is favorited or
#              logged (fdc-<FDC id>; the page sends the record, the lambda
#              never reads the catalog). Editing or deleting one leaves logged
#              days as they were: entries keep the values they were logged with.
#              A food with `recipe` is a recipe (#208), see below.
CUSTOM_ID_RE = re.compile(r'^my-[a-z0-9-]{1,60}$')
CATALOG_ID_RE = re.compile(r'^fdc-(\d{1,10})$')
MAX_OWN_FOODS = 500
MAX_FAVORITES = 500
FOOD_KEYS = ('id', 'name', 'unit', 'default_servings', 'section', 'serving', 'tip', 'notes', 'nutrients', 'unknown', 'source')
# Refinements a food can carry besides the trackable nutrients (see plan.yaml).
FOOD_EXTRA_NUTRIENTS = ('oxalate_max_mg', 'added_sugar_g')
OWN_ORDER = 100000   # own foods list after the shared ones within a section


def _own_id(food_id):
    return isinstance(food_id, str) and bool(CUSTOM_ID_RE.match(food_id) or CATALOG_ID_RE.match(food_id))


def _read_foods(foods):
    """The foods part of a saved file; malformed pieces are dropped."""
    foods = _dict(foods)
    fav = foods.get('favorites')
    favorites = list(dict.fromkeys(f for f in fav if isinstance(f, str)))[:MAX_FAVORITES] if isinstance(fav, list) else None
    custom = {k: v for k, v in _dict(foods.get('custom')).items() if _own_id(k) and isinstance(v, dict) and isinstance(v.get('name'), str)
              and ('recipe' not in v or _is_recipe(v['recipe']))}
    return {'favorites': favorites, 'custom': custom}


def _clean_food(knowledge, raw, food_id):
    """A person's own food, checked like plan.yaml's items. Raises ValueError."""
    if not isinstance(raw, dict):
        raise ValueError('food must be an object')
    for k in raw:
        if k not in FOOD_KEYS:
            raise ValueError(f'Unknown food field: {k}')
    name = _text(raw.get('name'), 'name', 80)
    if not name:
        raise ValueError('A food needs a name')
    out = {'name': name, 'unit': _text(raw.get('unit'), 'unit', 30),
           'default_servings': _num(raw.get('default_servings', 1), 'default_servings', 0.01, 50),
           'section': _text(raw.get('section'), 'section', 30), 'serving': _text(raw.get('serving'), 'serving', 80),
           'tip': _text(raw.get('tip'), 'tip', 120), 'notes': _text(raw.get('notes'), 'notes', 4000)}
    allowed = list(knowledge['trackable']) + list(FOOD_EXTRA_NUTRIENTS)
    nutrients = raw.get('nutrients')
    nutrients = {} if nutrients is None else nutrients
    if not isinstance(nutrients, dict):
        raise ValueError('nutrients must be an object')
    out['nutrients'] = {}
    for k, v in nutrients.items():
        if k not in allowed:
            raise ValueError(f'Unknown nutrient: {k}')
        if v is not None:
            out['nutrients'][k] = _num(v, k, 0, 100000)
    n = out['nutrients']
    if n.get('added_sugar_g', 0) > n.get('sugar_g', 0):
        raise ValueError('added sugar can\'t be more than sugar')
    if 'oxalate_max_mg' in n and n['oxalate_max_mg'] < n.get('oxalate_mg', 0):
        raise ValueError('worst-case oxalate can\'t be below oxalate')
    # Each kind of fat is part of the total fat (labels round, so allow 1 g).
    for k, what in (('saturated_fat_g', 'saturated'), ('unsaturated_fat_g', 'unsaturated'), ('trans_fat_g', 'trans')):
        if k in n and 'fat_g' in n and n[k] > n['fat_g'] + 1:
            raise ValueError(f'{what} fat can\'t be more than total fat')
    # Nutrients the source has no number for (USDA has no oxalate): shown as
    # unknown, not as 0. A value given for one makes it known.
    unknown = raw.get('unknown')
    unknown = [] if unknown is None else unknown
    if not isinstance(unknown, list) or any(k not in allowed for k in unknown):
        raise ValueError('unknown must list nutrients')
    unknown = [k for k in dict.fromkeys(unknown) if k not in n]
    if unknown:
        out['unknown'] = unknown
    m = CATALOG_ID_RE.match(food_id or '')
    if m:
        out['source'] = f'fdc:{m.group(1)}'
    return out


# ---- Recipes (#208): an own food made of other foods
# recipe: {servings, parts: [{item_id, amount, name, unit, per, unknown}]}
#   servings   how many of the recipe's unit it all makes
#   amount     of that food's own unit (1.5 cups)
#   per, ...   the food as it was when the recipe was saved
# The nutrients aren't saved: they're added up on every read from the foods as
# they are now, so editing a food changes the recipes it's in, but never a
# logged day (entries keep their own values). `per` stands in for a food that
# can't be looked up: a USDA food that isn't yours, or one deleted since.
# A recipe can't be part of another recipe.
MAX_RECIPE_PARTS = 30
FAT_KEYS = ('fat_g', 'saturated_fat_g', 'unsaturated_fat_g', 'trans_fat_g')


def _is_recipe(r):
    return isinstance(r, dict) and _is_num(r.get('servings')) and r['servings'] > 0 and isinstance(r.get('parts'), list) and \
        all(isinstance(p, dict) and isinstance(p.get('item_id'), str) and _is_num(p.get('amount')) for p in r['parts'])


def _part_now(shared, doc, item_id):
    """{name, unit, per, unknown} of a food as it is now, or None if it's gone
    (or can't be in a recipe). shared: {id: item}."""
    food = doc['foods']['custom'].get(item_id) or shared.get(item_id)
    if not food or 'recipe' in food or food.get('kind') == 'habit':
        return None
    per = dict(_dict(food.get('nutrients')))
    unknown = list(food.get('unknown') or [])
    if per.get('fat_g') is None:   # no number for total fat: none for its kinds (as on the page)
        unknown += [k for k in FAT_KEYS if k not in unknown and k not in per]
    return {'name': food['name'], 'unit': food.get('unit', ''), 'per': per, **({'unknown': unknown} if unknown else {})}


def _recipe_now(shared, doc, recipe):
    """The recipe with its parts as they are now, and its nutrients per serving."""
    parts = [{**p, **(_part_now(shared, doc, p['item_id']) or {'gone': True})} for p in recipe['parts']]
    total, unknown = {}, []
    varies = any('oxalate_max_mg' in _dict(p.get('per')) for p in parts)
    for p in parts:
        per = dict(_dict(p.get('per')))
        if varies:   # worst case: each part at its own, or at its usual number
            per.setdefault('oxalate_max_mg', per.get('oxalate_mg', 0))
        for k, v in per.items():
            total[k] = total.get(k, 0) + v * p['amount']
        unknown += [k for k in p.get('unknown') or [] if k not in unknown]
    return {'servings': recipe['servings'], 'parts': parts}, {k: round(v / recipe['servings'], 4) for k, v in total.items()}, unknown


def _clean_recipe(knowledge, doc, raw, old):
    """A recipe as typed. A part can carry `food`, the page's record of a USDA
    food that isn't the person's own; `old` is the recipe being edited, whose
    parts may be foods that are gone by now. Raises ValueError."""
    if not isinstance(raw, dict) or any(k not in ('servings', 'parts') for k in raw):
        raise ValueError('recipe must be {servings, parts}')
    servings = _num(raw.get('servings'), 'servings', 0.01, 1000)
    parts = raw.get('parts')
    if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_RECIPE_PARTS:
        raise ValueError(f'A recipe needs 1 to {MAX_RECIPE_PARTS} foods')
    shared = {i['id']: i for i in knowledge['items']}
    before = {p['item_id']: p for p in _dict(old).get('parts', [])}
    out = {}
    for p in parts:
        if not isinstance(p, dict) or not isinstance(p.get('item_id'), str):
            raise ValueError('each part of a recipe must be a food')
        item_id = p['item_id']
        if item_id in out:
            raise ValueError('Each food can be in a recipe once; change its amount instead')
        if 'recipe' in doc['foods']['custom'].get(item_id, {}):
            raise ValueError("A recipe can't be part of another recipe")
        food = _part_now(shared, doc, item_id)
        if food is None and CATALOG_ID_RE.match(item_id) and p.get('food') is not None:
            clean = _clean_food(knowledge, p['food'], item_id)
            food = _part_now({item_id: clean}, doc, item_id)
        if food is None and item_id in before:
            food = {k: before[item_id][k] for k in ('name', 'unit', 'per', 'unknown') if k in before[item_id]}
        if food is None:
            raise ValueError('Unknown item')
        out[item_id] = {'item_id': item_id, 'amount': _num(p.get('amount'), 'amount', 0.001, 10000), **food}
    return {'servings': servings, 'parts': list(out.values())}


def _keep_in_recipes(doc, food_id):
    """Before a food is deleted: the recipes it's in keep it as it is now."""
    now = _part_now({}, doc, food_id)
    for food in doc['foods']['custom'].values():
        for p in _dict(food.get('recipe')).get('parts', []):
            if now and p['item_id'] == food_id:
                p.pop('unknown', None)
                p.update(now)


def _own_item(knowledge, doc, food_id, food, shared=None):
    """An own food in the shape of a plan.yaml item (what the page and logging use)."""
    if 'recipe' in food:
        shared = shared if shared is not None else {i['id']: i for i in knowledge['items']}
        recipe, nutrients, unknown = _recipe_now(shared, doc, food['recipe'])
        plain = {k: v for k, v in food.items() if k != 'recipe'}
        return {**_own_item(knowledge, doc, food_id, {**plain, 'nutrients': nutrients, 'unknown': unknown}), 'recipe': recipe}
    return {'id': food_id, 'name': food['name'], 'kind': 'food', 'unit': food.get('unit', ''),
            'default_servings': food.get('default_servings', 1), 'section': food.get('section', ''), 'order': OWN_ORDER,
            'nutrients': dict(_dict(food.get('nutrients'))), 'serving': food.get('serving', ''), 'tip': food.get('tip', ''),
            'notes': food.get('notes', ''), 'archived': False, 'own': True,
            **({'unknown': food['unknown']} if food.get('unknown') else {}), **({'source': food['source']} if food.get('source') else {})}


def _add_own(doc, food_id, food):
    custom = doc['foods']['custom']
    if food_id not in custom and len(custom) >= MAX_OWN_FOODS:
        raise ValueError(f'At most {MAX_OWN_FOODS} foods of your own; delete some on My Plan first')
    custom[food_id] = food


def _food_item(knowledge, doc, item_id, food=None):
    """A shared (plan.yaml) item or one of the person's own. A USDA catalog food
    that isn't theirs yet is copied in from `food` (the record the page sent)."""
    if not isinstance(item_id, str):
        raise ValueError('Unknown item')
    item = next((i for i in knowledge['items'] if i['id'] == item_id), None)
    if item:
        return item
    own = doc['foods']['custom'].get(item_id)
    if own:
        return _own_item(knowledge, doc, item_id, own)
    if CATALOG_ID_RE.match(item_id) and food is not None:
        clean = _clean_food(knowledge, food, item_id)
        _add_own(doc, item_id, clean)
        return _own_item(knowledge, doc, item_id, clean)
    raise ValueError('Unknown item')


def _favorites(knowledge, doc):
    """The person's favorites that still exist, in their order."""
    shared = [i['id'] for i in knowledge['items'] if not i.get('archived')]
    fav = doc['foods']['favorites']
    if fav is None:   # foods in a group only show on Today once starred
        return [i['id'] for i in knowledge['items'] if not i.get('archived') and not i.get('group')]
    known = set(shared) | set(doc['foods']['custom'])
    return [f for f in fav if f in known]


def _set_favorite(knowledge, doc, item_id, on):
    fav = _favorites(knowledge, doc)
    if on and item_id not in fav:
        if len(fav) >= MAX_FAVORITES:
            raise ValueError(f'At most {MAX_FAVORITES} favorites')
        fav.append(item_id)
    elif not on:
        fav = [f for f in fav if f != item_id]
    doc['foods']['favorites'] = fav


def _new_food_id(name):
    slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:40].strip('-') or 'food'
    return f'my-{slug}-{secrets.token_hex(3)}'


NUTRIENT_KEY_RE = re.compile(r'^[a-z0-9_]{1,40}$')
MAX_CHART = 8   # one color each from the chart palette
MAX_ORDER = 40  # the person's nutrient order (My Plan); more than there are nutrients
CLOCK_RE = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')
UI_CHOICES = {'weight_unit': ('lb', 'kg'), 'fluid_unit': ('oz', 'ml')}
# past_meals: show "+ Past meal"; onboarded: the first-run setup is done or
# skipped (#194), so the page stops offering it.
UI_FLAGS = ('past_meals', 'onboarded')
SITTING_MIN = (15, 120)   # minutes: taps this close together are one meal


def _clean_ui(ui, strict=False):
    """Page settings. strict: raise on bad input (a save) instead of dropping it (a read)."""
    ui = ui if isinstance(ui, dict) else {}
    out = {}
    chart = ui.get('chart')
    if chart is not None:
        ok = isinstance(chart, list) and 1 <= len(chart) <= MAX_CHART and all(isinstance(k, str) and NUTRIENT_KEY_RE.match(k) for k in chart)
        if ok:
            out['chart'] = list(dict.fromkeys(chart))
        elif strict:
            raise ValueError(f'chart must list 1 to {MAX_CHART} nutrients')
    order = ui.get('order')
    if order is not None:
        ok = isinstance(order, list) and len(order) <= MAX_ORDER and all(isinstance(k, str) and NUTRIENT_KEY_RE.match(k) for k in order)
        if ok:
            out['order'] = list(dict.fromkeys(order))
        elif strict:
            raise ValueError(f'order must list up to {MAX_ORDER} nutrients')
    for key in UI_FLAGS:
        if key in ui:
            if isinstance(ui[key], bool):
                out[key] = ui[key]
            elif strict:
                raise ValueError(f'{key} must be true or false')
    for key, choices in UI_CHOICES.items():
        if key in ui:
            if ui[key] in choices:
                out[key] = ui[key]
            elif strict:
                raise ValueError(f"{key} must be {' or '.join(choices)}")
    for key in ('wake', 'sleep'):   # waking hours, HH:MM (fluid pacing)
        if key in ui:
            if isinstance(ui[key], str) and CLOCK_RE.match(ui[key]):
                out[key] = ui[key]
            elif strict:
                raise ValueError(f'{key} must be a time like 07:00')
    if out.get('wake') is not None and out.get('wake') == out.get('sleep') and strict:
        raise ValueError('wake and sleep must be different times')
    if 'sitting_min' in ui:
        v = ui['sitting_min']
        if isinstance(v, int) and not isinstance(v, bool) and SITTING_MIN[0] <= v <= SITTING_MIN[1]:
            out['sitting_min'] = v
        elif strict:
            raise ValueError(f'sitting_min must be a whole number from {SITTING_MIN[0]} to {SITTING_MIN[1]}')
    return out


def _read(key):
    """(json, etag) or (None, None) if the object doesn't exist."""
    try:
        resp = s3.get_object(Bucket=BUCKET_NAME, Key=key)
    except ClientError as e:
        if e.response['Error']['Code'] != 'NoSuchKey':
            raise
        return None, None
    return json.loads(resp['Body'].read().decode('utf-8')), resp['ETag']


def _is_conflict(e):
    err = e.response.get('Error', {})
    return err.get('Code') in ('PreconditionFailed', 'ConditionalRequestConflict') or \
        e.response.get('ResponseMetadata', {}).get('HTTPStatusCode') in (409, 412)


def _write(key, doc, etag):
    """Write only if the object is still at `etag` (or still absent when None)."""
    doc['metadata']['last_updated'] = utcnow().isoformat()
    cond = {'IfMatch': etag} if etag else {'IfNoneMatch': '*'}
    args = dict(Bucket=BUCKET_NAME, Key=key, Body=json.dumps(doc, indent=2), ContentType='application/json')
    resp = s3.put_object(**args, **cond)
    return resp.get('ETag')


def load_user_doc(user):
    """(doc, etag) for this user; etag None = not saved yet."""
    key = user_doc_key(user)
    raw, etag = _read(key)
    if raw is not None:
        return _normalize(raw, user), etag
    if user['role'] == 'owner':
        legacy, _ = _read(NUTRITION_FILE)
        if legacy is not None:
            doc = _normalize(legacy, user)
            doc['metadata']['migrated_from'] = NUTRITION_FILE
            doc['metadata']['migrated_at'] = utcnow().isoformat()
            try:
                return doc, _write(key, doc, None)
            except ClientError as e:
                if not _is_conflict(e):
                    raise
                raw, etag = _read(key)   # another request migrated it first
                return _normalize(raw, user), etag
    return _blank_doc(user), None


def update_user_doc(user, change):
    """Load, apply change(doc), save conditionally; retry on a clash. Returns the saved doc."""
    key = user_doc_key(user)
    for _ in range(SAVE_ATTEMPTS):
        doc, etag = load_user_doc(user)
        change(doc)
        try:
            _write(key, doc, etag)
            return doc
        except ClientError as e:
            if not _is_conflict(e):
                raise
    raise SaveConflict()


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _apply_layer(targets, layer):
    """A base / module / goal layer: changes only what it names (None removes a bound)."""
    for k, t in _dict(layer).items():
        if not isinstance(t, dict):
            continue
        cur = dict(targets.get(k, {}))
        given = {b: t[b] for b in TARGET_BOUNDS if b in t and (t[b] is None or _is_num(t[b]))}
        if any(given.get(b) is not None for b in ABS_BOUNDS):   # one kind of range replaces the other
            for b in PER_LB_BOUNDS:
                cur.pop(b, None)
        if any(given.get(b) is not None for b in PER_LB_BOUNDS):
            for b in ABS_BOUNDS:
                cur.pop(b, None)
        for b, v in given.items():
            if v is None:
                cur.pop(b, None)
            else:
                cur[b] = v
        for key in ('notes', 'covered_ca_ox', 'max_on'):
            if key in t:
                cur[key] = t[key]
        targets[k] = cur


def _own_target(cur, over):
    """The person's own target replaces the range (all four bounds), keeping the notes.
    A malformed one (hand-edited file) is ignored rather than clearing the range."""
    if any(b not in TARGET_BOUNDS or not _is_num(v) for b, v in over.items()):
        return cur
    out = {key: v for key, v in cur.items() if key not in TARGET_BOUNDS}
    out.update({b: over[b] for b in TARGET_BOUNDS if _is_num(over.get(b))})
    if 'max' not in out:
        out.pop('max_on', None)
    return out


def effective_settings(knowledge, doc):
    """What this person sees: modules on, nutrients tracked, and targets (with
    and without their own overrides). See the layers above user_doc_key."""
    s = doc['settings']
    preset = s.get('preset') or {}
    base = knowledge['bases'].get(preset.get('base')) if preset.get('base') else None
    goals = [knowledge['goals'][g] for g in knowledge['goals'] if g in (preset.get('goals') or [])]   # in the file's order
    from_goals = {m for g in goals for m in g.get('modules') or []}
    modules = {m: s['modules'].get(m, m in from_goals) for m in knowledge['modules']}

    targets = {k: dict(v) for k, v in knowledge['targets'].items() if isinstance(v, dict)}
    if base:
        _apply_layer(targets, base.get('targets'))
    for name, mod in knowledge['modules'].items():
        if modules[name]:
            _apply_layer(targets, _dict(mod).get('targets'))
    for g in goals:
        _apply_layer(targets, g.get('targets'))

    # A nutrient that only a module gives a target to (oxalate) comes and goes with it.
    module_only = {k: name for name, mod in knowledge['modules'].items() for k in _dict(_dict(mod).get('targets'))
                   if k not in knowledge['targets']}
    tracked = [k for k in knowledge['trackable']
               if (k not in module_only or modules[module_only[k]])
               and s['tracking'].get(k, k not in knowledge['untracked'])]
    keep = lambda k: k in tracked or (k not in knowledge['trackable'] and (k not in module_only or modules[module_only[k]]))
    preset_targets = {k: v for k, v in targets.items() if keep(k)}
    own = {k: _own_target(v, s['targets'][k]) if k in s['targets'] else v for k, v in preset_targets.items()}
    return {'modules': modules, 'tracked': tracked, 'preset_targets': preset_targets, 'targets': own}


def effective_targets(knowledge, doc):
    return effective_settings(knowledge, doc)['targets']


def _num(value, name, lo=0, hi=100000):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{name} must be a number')
    if not lo <= value <= hi:
        raise ValueError(f'{name} must be between {lo} and {hi}')
    return value


def _text(value, name, max_len):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise ValueError(f'{name} must be text')
    value = value.strip()
    if len(value) > max_len:
        raise ValueError(f'{name} is too long (max {max_len})')
    return value


def _date(value):
    if not isinstance(value, str) or not DATE_RE.match(value):
        raise ValueError('date must be YYYY-MM-DD')
    try:
        datetime.strptime(value, '%Y-%m-%d')
    except ValueError:
        raise ValueError('date is not a real calendar date') from None
    return value


MAX_EVENTS = 200


def _eaten_at(value, date):
    """Optional ISO time the serving was eaten; None means untimed."""
    if value in (None, ''):
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('at must be an ISO time')
    try:
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('at must be an ISO time') from None
    # The day key is local; allow for any timezone offset around it.
    if abs((t.date() - datetime.strptime(date, '%Y-%m-%d').date()).days) > 1:
        raise ValueError('at must be on (or next to) the logged date')
    return value


MAX_MEAL_ITEMS = 30
MAX_LOG_MANY = 50


def _set_servings(doc, date, item, servings, at):
    """Set a day's servings of one item; the change is recorded as an event at `at`."""
    day = doc['days'].setdefault(date, {'entries': {}, 'note': ''})
    if servings == 0:
        day['entries'].pop(item['id'], None)
    else:
        prev = day['entries'].get(item['id']) or {}
        # Each change is an event (when it was eaten, +/- servings), so
        # the page can group meals into sittings. Entries from before
        # events existed start with their total as one untimed event.
        events = list(prev.get('events') or ([{'at': None, 'servings': prev['servings']}] if prev.get('servings') else []))
        delta = round(servings - (prev.get('servings') or 0), 4)
        if delta:
            events.append({'at': at, 'servings': delta})
        day['entries'][item['id']] = {
            'servings': servings,
            'per': dict(item.get('nutrients', {})),
            'name': item['name'],
            'unit': item.get('unit', ''),
            'logged_at': prev.get('logged_at') or utcnow().isoformat(),
            'events': events[-MAX_EVENTS:],
        }
    if not day['entries'] and not day.get('note'):
        del doc['days'][date]


def _clean_preset(knowledge, preset):
    """{base, goals} or None (no preset: the general numbers)."""
    if preset is None:
        return None
    if not isinstance(preset, dict):
        raise ValueError('preset must be {base, goals}')
    base, goals = preset.get('base'), preset.get('goals') or []
    if base is not None and base not in knowledge['bases']:
        raise ValueError(f"base must be one of: {', '.join(knowledge['bases'])} (or none)")
    if not isinstance(goals, list) or any(g not in knowledge['goals'] for g in goals):
        raise ValueError(f"goals must be from: {', '.join(knowledge['goals'])}")
    return {'base': base, 'goals': [g for g in knowledge['goals'] if g in goals]}


def _clean_map(body, field, allowed, what):
    m = body.get(field)
    if m is None:
        return {}
    if not isinstance(m, dict):
        raise ValueError(f'{field} must be an object')
    for k in m:
        if k not in allowed:
            raise ValueError(f'Unknown {what}: {k}')
    return m


def _clean_bounds(bounds, key):
    """The person's own target: min/max, or min_per_lb/max_per_lb; {} = no target."""
    if not isinstance(bounds, dict) or any(b not in TARGET_BOUNDS for b in bounds):
        raise ValueError(f'{key}: a target is min/max or min_per_lb/max_per_lb')
    out = {}
    for b, v in bounds.items():
        if v is None:
            continue
        out[b] = _num(v, f'{key} {b}', 0, 10 if b.endswith('per_lb') else 100000)
    if any(b in out for b in ABS_BOUNDS) and any(b in out for b in PER_LB_BOUNDS):
        raise ValueError(f'{key}: use either min/max or per-lb, not both')
    for lo, hi in (ABS_BOUNDS, PER_LB_BOUNDS):
        if lo in out and hi in out and out[lo] > out[hi]:
            raise ValueError(f'{key}: the minimum is above the maximum')
    return out


def _log(doc, knowledge, body):
    date = _date(body.get('date'))
    servings = _num(body.get('servings'), 'servings', 0, 50)
    item = _food_item(knowledge, doc, body.get('item_id'), body.get('food'))
    _set_servings(doc, date, item, servings, _eaten_at(body.get('at'), date))


def log_many(doc, knowledge, body):
    """Several `log` changes in one save (a burst of taps on different foods).
    One that can't be saved doesn't lose the rest: returns those, as
    [{item_id, error}]. Raises ValueError if none can be."""
    changes = body.get('changes')
    if not isinstance(changes, list) or not 1 <= len(changes) <= MAX_LOG_MANY or not all(isinstance(c, dict) for c in changes):
        raise ValueError(f'changes must list 1 to {MAX_LOG_MANY} foods')
    refused = []
    for c in changes:
        try:
            _log(doc, knowledge, c)
        except ValueError as e:
            refused.append({'item_id': c.get('item_id'), 'error': str(e)})
    if len(refused) == len(changes):
        raise ValueError(refused[0]['error'])
    return refused


def apply_nutrition_action(doc, knowledge, body):
    """Mutate the personal doc for one POSTed action. Raises ValueError on bad input."""
    action = body.get('action')

    if action == 'log':
        _log(doc, knowledge, body)

    elif action == 'log_meal':
        # A whole past meal in one save: each item's servings are added at
        # one time (the page's "Add past meal").
        date = _date(body.get('date'))
        at = _eaten_at(body.get('at'), date)
        if at is None:
            raise ValueError('at (when it was eaten) is required')
        items = body.get('items')
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_MEAL_ITEMS:
            raise ValueError(f'items must list 1 to {MAX_MEAL_ITEMS} foods')
        adds = {}
        for it in items:
            if not isinstance(it, dict):
                raise ValueError('each item must be an object')
            item = _food_item(knowledge, doc, it.get('item_id'), it.get('food'))
            adds[item['id']] = (item, adds.get(item['id'], (item, 0))[1] + _num(it.get('servings'), 'servings', 0.01, 50))
        entries = doc['days'].get(date, {}).get('entries', {})
        totals = [(item, round((entries.get(item['id'], {}).get('servings') or 0) + add, 4)) for item, add in adds.values()]
        for item, total in totals:   # check them all before changing any
            if total > 50:
                raise ValueError(f"{item['name']}: at most 50 servings a day")
        for item, total in totals:
            _set_servings(doc, date, item, total, at)

    elif action == 'note':
        date = _date(body.get('date'))
        note = _text(body.get('note'), 'note', 4000)
        day = doc['days'].setdefault(date, {'entries': {}, 'note': ''})
        day['note'] = note
        if not day['entries'] and not note:
            del doc['days'][date]

    elif action == 'favorite':
        # on: true lists it on Today; a catalog food is copied in first (food).
        on, item_id = body.get('on'), body.get('item_id')
        if not isinstance(on, bool):
            raise ValueError('on must be true or false')
        if on:
            item_id = _food_item(knowledge, doc, item_id, body.get('food'))['id']
        _set_favorite(knowledge, doc, item_id, on)

    elif action == 'save_food':
        # A new food (no id) of the person's own, which goes on Today, or an
        # edit of one they have. Shared (plan.yaml) foods can't be edited.
        # With `recipe`, a food made of others: its nutrients are worked out.
        food = body.get('food')
        food_id = food.get('id') if isinstance(food, dict) else None
        old = doc['foods']['custom'].get(food_id) if isinstance(food_id, str) else None
        recipe = None
        if isinstance(food, dict) and 'recipe' in food:
            food = dict(food)
            recipe = _clean_recipe(knowledge, doc, food.pop('recipe'), _dict(old).get('recipe'))
            if food.get('nutrients') or food.get('unknown'):
                raise ValueError("A recipe's nutrients come from its foods")
        if old and ('recipe' in old) != (recipe is not None):
            # Also what a page loaded before recipes existed would send.
            raise ValueError('That one is a recipe; reload the page to edit it' if 'recipe' in old else "A food can't be turned into a recipe; add a new one")
        if food_id in (None, ''):
            clean = _clean_food(knowledge, food, None)
            if recipe:
                clean['recipe'] = recipe
            food_id = _new_food_id(clean['name'])
            _add_own(doc, food_id, clean)
            _set_favorite(knowledge, doc, food_id, True)
        elif old:
            doc['foods']['custom'][food_id] = {**_clean_food(knowledge, food, food_id), **({'recipe': recipe} if recipe else {})}
        else:
            raise ValueError('Only your own foods can be edited')

    elif action == 'delete_food':
        # Logged days keep it (entries carry its name and values).
        food_id = body.get('item_id')
        if food_id not in doc['foods']['custom']:
            raise ValueError('Only your own foods can be deleted')
        _keep_in_recipes(doc, food_id)
        del doc['foods']['custom'][food_id]
        if doc['foods']['favorites'] is not None:
            doc['foods']['favorites'] = [f for f in doc['foods']['favorites'] if f != food_id]

    elif action == 'save_profile':
        # Only the fields sent are changed.
        if 'weight_lb' in body:
            weight = body.get('weight_lb')
            if weight in (None, ''):
                doc['profile'].pop('weight_lb', None)
            else:
                doc['profile']['weight_lb'] = _num(weight, 'weight_lb', 50, 700)

    elif action == 'save_settings':
        # Only what's sent changes. reset: 'preset' first drops the person's
        # own targets, modules and tracking (back to exactly the preset).
        s = doc['settings']
        changed = False
        if body.get('reset') is not None:
            if body['reset'] != 'preset':
                raise ValueError('reset must be "preset"')
            s['targets'], s['modules'], s['tracking'] = {}, {}, {}
            changed = True
        if 'preset' in body:
            s['preset'] = _clean_preset(knowledge, body['preset'])
            if s['preset'] is None:
                del s['preset']
            # A module switched by hand to what the new goals give anyway is
            # no longer a choice of the person's own.
            from_goals = {m for g in (s.get('preset') or {}).get('goals', []) for m in knowledge['goals'][g].get('modules') or []}
            s['modules'] = {m: on for m, on in s['modules'].items() if on != (m in from_goals)}
            changed = True
        for k, bounds in _clean_map(body, 'targets', knowledge['trackable'], 'nutrient').items():
            if bounds is None:
                s['targets'].pop(k, None)
            else:
                s['targets'][k] = _clean_bounds(bounds, k)
            changed = True
        for field, allowed, what in (('modules', list(knowledge['modules']), 'module'), ('tracking', knowledge['trackable'], 'nutrient')):
            for k, on in _clean_map(body, field, allowed, what).items():
                if on is None:
                    s[field].pop(k, None)
                elif isinstance(on, bool):
                    s[field][k] = on
                else:
                    raise ValueError(f'{field}.{k} must be true, false or null')
                changed = True
        if 'ui' in body:
            ui = _clean_ui(body.get('ui'), strict=True)
            merged = {**s['ui'], **ui}
            if 'wake' in merged and merged.get('wake') == merged.get('sleep'):
                raise ValueError('wake and sleep must be different times')
            s['ui'].update(ui)
            changed = changed or bool(ui)
        if not changed:
            raise ValueError('Nothing to save')

    else:
        raise ValueError('Unknown action')


def nutrition_notes(doc, knowledge, user):
    """/nutrition-notes (?notes=1): the general notes, the notes of each module
    the person has on, and the owner's own reference (owners only)."""
    on = effective_settings(knowledge, doc)['modules']
    out = {'knowledge': knowledge['knowledge'],
           'modules': [{'name': m, 'label': _dict(v).get('label', m), 'notes': _dict(v).get('notes', '')}
                       for m, v in knowledge['modules'].items() if on.get(m) and _dict(v).get('notes')]}
    if user['role'] == 'owner':
        out['reference'] = knowledge['reference']
    return out


def _items_for(knowledge, doc, user, full=None):
    # Each shared food's long notes are the owner's own (who it's for, what
    # was tried); everyone else gets the short serving and tip lines. Then the
    # person's own foods (own: true). full: every shared food, when knowledge
    # has fewer (a brief reply), for the recipes that use one of the rest.
    every = {i['id']: i for i in (full or knowledge)['items']}
    shared = knowledge['items'] if user['role'] == 'owner' else [{k: v for k, v in item.items() if k != 'notes'} for item in knowledge['items']]
    return shared + [_own_item(knowledge, doc, k, v, every) for k, v in doc['foods']['custom'].items()]


def nutrition_response(doc, knowledge, user, brief=False):
    # Notes are their own request (/nutrition-notes, ?notes=1).
    # brief: a save's reply leaves out the shared foods in groups (hundreds,
    # and the page already has them), when the page asks for that.
    if brief:
        full, knowledge = knowledge, {**knowledge, 'items': [i for i in knowledge['items'] if not i.get('group')]}
        return {**nutrition_response(doc, full, user), 'items': _items_for(knowledge, doc, user, full), 'brief': True}
    eff = effective_settings(knowledge, doc)
    s = doc['settings']
    return {'items': _items_for(knowledge, doc, user), 'favorites': _favorites(knowledge, doc), 'targets': eff['targets'], 'preset_targets': eff['preset_targets'],
            'tracked': eff['tracked'], 'trackable': knowledge['trackable'], 'untracked': knowledge['untracked'], 'modules': eff['modules'],
            'preset': s.get('preset'), 'own': {'targets': s['targets'], 'modules': s['modules'], 'tracking': s['tracking']},
            # what can be picked on My Plan
            'choices': {'bases': {k: {'label': v.get('label', k)} for k, v in knowledge['bases'].items()},
                        'goals': {k: {'label': v.get('label', k), 'about': v.get('about', ''), 'modules': v.get('modules', [])} for k, v in knowledge['goals'].items()},
                        'modules': {k: {'label': _dict(v).get('label', k), 'about': _dict(v).get('about', '')} for k, v in knowledge['modules'].items()}},
            'days': doc['days'], 'profile': doc['profile'], 'ui': s['ui'], 'owner': user['role'] == 'owner',
            'log_many': MAX_LOG_MANY,   # tells the page it may send several changes in one save
            'recipe_parts': MAX_RECIPE_PARTS}   # ... and that it may offer recipes


DELETE_CONFIRM = 'delete'


def handle_nutrition(event, headers, user):
    """GET: page data (?export=1: just this user's own file). POST: one action."""
    method = event['httpMethod']
    reply = lambda code, body: {'statusCode': code, 'headers': headers, 'body': json.dumps(body)}
    try:
        if method == 'GET':
            query = event.get('queryStringParameters') or {}
            if query.get('notes'):
                (doc, _), knowledge = _at_once(lambda: load_user_doc(user), get_knowledge)
                return reply(200, nutrition_notes(doc, knowledge, user))
            if query.get('export'):
                return reply(200, load_user_doc(user)[0])
            (doc, _), knowledge = _at_once(lambda: load_user_doc(user), get_knowledge)   # both reads together
            return reply(200, nutrition_response(doc, knowledge, user))
        if method != 'POST':
            return reply(405, {'error': 'Method not allowed'})
        try:
            body = json.loads(event.get('body') or '{}')
        except json.JSONDecodeError:
            body = None
        if not isinstance(body, dict):
            return reply(400, {'error': 'Body must be a JSON object'})
        knowledge = get_knowledge()
        if body.get('action') == 'delete_all_data':
            # Replaced by a fresh file (not deleted, so the pre-#186 file is
            # never copied back); old versions expire with the bucket's rule.
            if body.get('confirm') != DELETE_CONFIRM:
                return reply(400, {'error': f'Type "{DELETE_CONFIRM}" to confirm'})
            fresh = _blank_doc(user)
            fresh['metadata']['reset_at'] = utcnow().isoformat()
            doc = update_user_doc(user, lambda d: (d.clear(), d.update(fresh)))
            return reply(200, nutrition_response(doc, knowledge, user, brief=body.get('brief') is True))
        try:   # a bad action raises before anything is written (checks can need the saved data: own foods, a day's total)
            refused = []
            def change(d):   # may run again if someone else saved meanwhile
                if body.get('action') == 'log_many':
                    refused[:] = log_many(d, knowledge, body)
                else:
                    apply_nutrition_action(d, knowledge, body)
            doc = update_user_doc(user, change)
        except ValueError as e:
            return reply(400, {'error': str(e)})
        saved = nutrition_response(doc, knowledge, user, brief=body.get('brief') is True)
        return reply(200, {**saved, 'refused': refused} if refused else saved)
    except SaveConflict:
        return reply(409, {'error': 'Busy saving, try again'})
    except Exception as e:
        print(f"Nutrition error: {type(e).__name__}")
        return reply(500, {'error': 'Internal server error'})



# ---------------------------------------------------------------------------
# Recurring checklist (/checklist)
#
# checklist_data.json in the private bucket holds everything, items included:
# nothing about the list lives in the repo. Each item:
#   id, name, area, notes,
#   recurrence: {type: interval, days: N}   every N days since last done
#               {type: daily}               daily, no streaks
#               {type: once}                one-off reminder: shown at the top
#                                           until checked off, which archives
#                                           it (undo brings it back)
#               {type: once, due: YYYY-MM-DD, remind_days: N}
#                                           one-off with a due date: kept out
#                                           of the way under "Later" until N
#                                           days before it's due
#   obe_at: one-offs only, set when one is let go as OBE ("overtaken by
#           events"): closed and archived without counting as done
#               {type: monthly, due: D, lead_days: N}
#                   due on day D of every month (1..31, clamped to the
#                   month's length, or -1 = last day, -2 = second to last,
#                   ... -7); it opens N days before (0..27). If it isn't
#                   checked off by D it stays open, overdue, until it is.
#               {type: window, from: F, to: T}
#                   the older shape of a monthly item, still read and
#                   accepted: opens on day F (1..28, or -1 = last day, ...)
#                   and is due on day T (1..31, clamped); if T comes before
#                   F it's due next month. The page saves it as monthly the
#                   next time it's edited.
#   since: optional YYYY-MM-DD counted as "last done" when nothing later
#          was checked off here (starting point for new items)
#   done: completion timestamps (UTC ISO), oldest first
#   done_by: {timestamp: {email, name}} for the ones someone it's shared with
#          checked off (see shared_check_off); left off when there are none
#   archived: hidden from the main list until unarchived
# Optional, and left off the item when empty:
#   space: id of a space (see SPACES below); the item then shows only there
#   code: short label like "A1", unique within its list (a space or the main list)
#   status: one-offs only, in_progress or waiting (to do = no status);
#           waiting_on: who or what it waits on. Done and OBE clear both.
#   links: [{label, url}], http(s) only, at most MAX_LINKS
# Timestamps are UTC so they can later be lined up with energy check-ins.
# The page works out what's due in local calendar days.
# ---------------------------------------------------------------------------
import uuid

CHECKLIST_FILE = 'checklist_data.json'


def _now_iso():
    return utcnow().replace(microsecond=0).isoformat() + 'Z'


def _int(value, name, lo, hi):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f'{name} must be a whole number')
    if not lo <= value <= hi:
        raise ValueError(f'{name} must be between {lo} and {hi}')
    return value


# Each person's checklist is its own file, users/<sub>/checklist.json (the
# owner's starts as a copy of the single-user CHECKLIST_FILE, which is left in
# place). Items can be shared with another person who uses the checklist,
# view-only unless `check` is on: item['share'] = [{email, notes, history,
# check}]. A space can be shared the same way (space['share']), which covers
# every item in it, including ones added later (_shares). Sharing copies just
# what's needed for the current status (name, recurrence, last done) into
# that person's inbox, shared/<hash of email>/checklist.json, keyed by the
# sharer; notes and the full check-off history go along only if chosen.
# The inbox is rewritten whenever the sharer saves, so it follows edits,
# check-offs and un-sharing. A recipient can't change anything shared, except
# that with `check` on they can check the item off and take their own
# check-off back (shared_check_off). That is saved in the sharer's file, the
# only place one person's request writes to another's.
# Nothing tells the sharer whether a typed email uses the checklist (the item
# keeps every email typed; only people who use it get a copy), so sharing
# can't be used to find out who's a member. A recipient sees a new sharer's
# items only after choosing to: share_from {sharer's account id: "shown" or
# "blocked"} in their own file; until then the page asks.
MAX_SHARE_FROM = 200
CLOSED_ONE_OFF_SHOWN_DAYS = 7   # a done/OBE shared one-off stays visible this long
DEFAULT_REMIND_DAYS = 7         # a dated one-off comes back this many days before it's due
DEFAULT_LEAD_DAYS = 7           # a monthly item opens this many days before its due day
_people_cache = {'at': 0, 'people': None}


def checklist_key(user):
    return user_doc_key(user).rsplit('/', 1)[0] + '/checklist.json'


def inbox_key(email):
    return 'shared/' + hashlib.sha256(email.strip().lower().encode()).hexdigest()[:32] + '/checklist.json'


def _checklist_doc(raw):
    raw = raw if isinstance(raw, dict) else {}
    contacts = [c for c in raw.get('contacts') or [] if isinstance(c, dict) and isinstance(c.get('email'), str)]
    share_from = {k: v for k, v in (raw.get('share_from') or {}).items()
                  if isinstance(k, str) and v in ('shown', 'blocked')} if isinstance(raw.get('share_from'), dict) else {}
    return {'version': 2, 'items': raw.get('items', []), 'spaces': raw.get('spaces', []),
            'contacts': contacts, 'share_from': share_from, 'metadata': raw.get('metadata', {})}


def load_checklist(user):
    """(doc, etag) for this user; etag None = not saved yet."""
    key = checklist_key(user)
    raw, etag = _read(key)
    if raw is not None:
        return _checklist_doc(raw), etag
    if user['role'] == 'owner':
        legacy, _ = _read(CHECKLIST_FILE)
        if legacy is not None:
            doc = _checklist_doc(legacy)
            doc['metadata'].update(migrated_from=CHECKLIST_FILE, migrated_at=_now_iso())
            try:
                return doc, _write(key, doc, None)
            except ClientError as e:
                if not _is_conflict(e):
                    raise
                raw, etag = _read(key)   # another request migrated it first
                return _checklist_doc(raw), etag
    return _checklist_doc({}), None


def checklist_people(user):
    """{email: name} of everyone else who may use the checklist. Only used to
    check a typed email; never sent to the page, so nobody sees who else uses it."""
    now = time.time()
    if _people_cache['people'] is None or now - _people_cache['at'] > MEMBER_CACHE_S:
        people = {e: e for e in OWNER_EMAILS}
        table = users_table()
        if table is not None:
            scan = {}
            while True:
                page = table.scan(**scan)
                for item in page.get('Items', []):
                    if not item.get('disabled') and 'checklist' in (item.get('tools') or []):
                        people[item['email'].lower()] = item.get('name') or item['email']
                if 'LastEvaluatedKey' not in page:
                    break
                scan = {'ExclusiveStartKey': page['LastEvaluatedKey']}
        _people_cache.update(at=now, people=people)
    return {e: n for e, n in _people_cache['people'].items() if e != user['email']}


EMAIL_RE = re.compile(r'^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$')
MAX_CONTACTS = 30


def clean_share(share):
    """The share list as typed. Every email is kept, whether or not it uses
    the checklist, so the answer never tells the sharer which do; only those
    who do get a copy (sync_shares)."""
    if share is None:
        return []
    if not isinstance(share, list) or len(share) > 20:
        raise ValueError('share must be a list')
    out = {}
    for s in share:
        email = str((s or {}).get('email', '')).strip().lower() if isinstance(s, dict) else ''
        if not EMAIL_RE.match(email):
            raise ValueError(f'"{email}" is not an email address' if email else 'Each person needs an email address')
        out[email] = {'email': email, 'notes': s.get('notes') is True, 'history': s.get('history') is True,
                      'check': s.get('check') is True}
    return list(out.values())


def remember_contacts(doc, emails, names):
    """People this user has shared with, newest first, offered next time."""
    old = [c for c in doc.get('contacts') or [] if c.get('email') not in emails]
    new = [{'email': e, 'name': names.get(e) or e} for e in emails]
    doc['contacts'] = (new + old)[:MAX_CONTACTS]


SHARE_OPTIONS = ('notes', 'history', 'check')


def _shares(doc, item):
    """{email: share} for everyone who sees this item: shared on its own,
    through its space (space['share'], same shape; it covers whatever is in
    the space now, so items added or moved in are shared and ones moved out
    aren't), or both, which adds up. `space` ({id, name}) is there only when
    the space is shared with them. An archived space shares nothing."""
    out = {s['email']: dict(s) for s in item.get('share') or []}
    space = next((sp for sp in doc['spaces'] if sp['id'] == item.get('space')), None) if item.get('space') else None
    if space and not space.get('archived'):
        for s in space.get('share') or []:
            own = out.get(s['email'], {})
            out[s['email']] = {'email': s['email'], 'space': {'id': space['id'], 'name': space['name']},
                               **{k: s.get(k) is True or own.get(k) is True for k in SHARE_OPTIONS}}
    return out


def _recipients(doc):
    return {email for it in doc['items'] for email in _shares(doc, it)}


def _shared_copy(item, share, now):
    """What a recipient sees of one item, or None if it's not worth showing.
    share: their entry from _shares."""
    rec = item['recurrence']
    closed = item.get('obe_at') or (item['done'][-1] if rec['type'] == 'once' and item['done'] else None)
    if item.get('archived'):
        if rec['type'] != 'once' or not closed:
            return None
        try:
            age = now - datetime.fromisoformat(closed.rstrip('Z'))
        except ValueError:
            return None
        if age.days >= CLOSED_ONE_OFF_SHOWN_DAYS:
            return None
    out = {k: item.get(k) for k in ('id', 'name', 'recurrence', 'since', 'created_at', 'archived', 'obe_at')}
    out['last_done'] = item['done'][-1] if item['done'] else None
    if share['notes']:
        out['notes'] = item.get('notes', '')
    if share['history']:
        out['done'] = list(item['done'])
    if share.get('space'):
        out['space'] = share['space']
    if share.get('check'):
        out['can_check'] = True
        # Only whether the last one was theirs: who else it's shared with is
        # the sharer's business.
        if _done_by(item, out['last_done']) == share['email']:
            out['yours'] = True
    return out


def sync_shares(user, before, doc, people):
    """Rewrite the inbox of everyone this user shares with (or just stopped
    sharing with). people: who uses the checklist; nobody else gets a copy.
    False if an inbox stayed busy and still has the old copy."""
    now, done = utcnow(), True
    everyone = [(it, _shares(doc, it)) for it in doc['items']]
    for email in sorted(before | _recipients(doc)):
        items = [c for it, shares in everyone if email in shares
                 for c in [_shared_copy(it, shares[email], now)] if c] if email in people else []
        key = inbox_key(email)
        for _ in range(SAVE_ATTEMPTS):
            raw, etag = _read(key)
            inbox = raw if isinstance(raw, dict) else {}
            inbox.setdefault('from', {})
            inbox.setdefault('metadata', {})
            if items:
                inbox['from'][user['sub']] = {'name': user.get('name') or user['email'], 'email': user['email'],
                                              'items': items, 'updated': _now_iso()}
            elif user['sub'] in inbox['from']:
                del inbox['from'][user['sub']]
            elif raw is None:
                break                    # nothing to write, nothing to clear
            try:
                _write(key, inbox, etag)
                break
            except ClientError as e:
                if not _is_conflict(e):
                    raise
        else:
            print('Checklist share: inbox busy, will catch up on the next save')
            done = False
    return done


def share_saved(user, before, doc, etag):
    """After a save: bring the shared copies up to date with `doc`, saved as
    `etag`. If the list was saved again meanwhile (another device, a delete),
    that save's copies may just have been overwritten with these older ones,
    bringing back something un-shared or deleted. So look again afterwards,
    and redo the copies from the newer list."""
    people = checklist_people(user)
    for _ in range(SAVE_ATTEMPTS):
        done = sync_shares(user, before, doc, people)
        latest, latest_etag = load_checklist(user)
        if latest_etag == etag:
            return done
        before, doc, etag = before | _recipients(doc), latest, latest_etag
    print('Checklist share: list busy, copies will catch up on the next save')
    return False


def delete_checklist(user):
    """Replace this person's checklist with an empty one (not deleted, so an
    owner's old single-user file is never copied back; earlier versions expire
    with the bucket's rule). What they shared goes first: once the list is
    empty nothing says who had a copy, so a failure here must leave it as is.
    The copies are cleared once more at the end, in case a save that was
    already under way put one back in between."""
    for _ in range(SAVE_ATTEMPTS):
        doc, etag = load_checklist(user)
        blank = _checklist_doc({'metadata': {'reset_at': _now_iso()}})
        if not sync_shares(user, _recipients(doc), blank, {}):
            break
        try:
            etag = _write(checklist_key(user), blank, etag)
        except ClientError as e:
            if not _is_conflict(e):
                raise
            continue
        try:
            share_saved(user, _recipients(doc), blank, etag)
        except Exception as e:      # the list and the copies are already cleared
            print(f"Checklist share error: {type(e).__name__}")
        return blank
    raise SaveConflict()


def still_shares(email):
    """Whether a sharer can still use the checklist. When their access ends
    their items stop showing: they could no longer untick them."""
    if email in OWNER_EMAILS:
        return True
    item = get_member(email)
    return bool(item and not item.get('disabled') and 'checklist' in (item.get('tools') or []))


def _at_once(*jobs):
    """Run independent reads (S3, the users table) at the same time; each is
    mostly waiting on the network. Results in order; the first error is raised.
    Set up any boto3 client a job needs before calling (creating one isn't
    thread-safe); see checklist_people's callers."""
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return [f.result() for f in [pool.submit(job) for job in jobs]]


def checklist_response(user, doc, inbox=None):
    """inbox (the raw shared inbox, or {} if none) may come already read.
    Who else uses the checklist is never sent: sharing is by typed email,
    with the people you've shared with before (doc contacts) offered."""
    if inbox is None:
        inbox = _read(inbox_key(user['email']))[0] or {}
    choice = doc.get('share_from') or {}
    shared, asking, blocked = [], [], []
    for sub, f in (inbox.get('from') or {}).items():
        if sub == user['sub'] or not f.get('items') or not still_shares(f['email'].lower()):
            continue
        who = {'id': sub, 'name': f['name'], 'email': f['email']}
        if choice.get(sub) == 'shown':
            shared.append({**who, 'items': f['items']})
        elif choice.get(sub) == 'blocked':
            blocked.append(who)
        else:
            asking.append({**who, 'count': len(f['items'])})   # names only until they say yes
    by_name = lambda f: f['name'].lower()   # noqa: E731
    return {**doc, 'me': user['email'], 'shared_with_me': sorted(shared, key=by_name),
            'share_requests': sorted(asking, key=by_name), 'share_blocked': sorted(blocked, key=by_name)}


def clean_recurrence(rec):
    if not isinstance(rec, dict):
        raise ValueError('recurrence is required')
    kind = rec.get('type')
    if kind == 'interval':
        return {'type': 'interval', 'days': _int(rec.get('days'), 'days', 1, 3650)}
    if kind == 'daily':
        return {'type': 'daily'}
    if kind == 'once':
        # Optional due date: until remind_days before it, the page tucks the
        # one-off away under "Later"; from then on it's back at the top.
        due = rec.get('due') or None
        if due is None:
            return {'type': 'once'}
        remind = rec.get('remind_days', DEFAULT_REMIND_DAYS)
        return {'type': 'once', 'due': _date(due), 'remind_days': _int(remind, 'remind days', 0, 365)}
    if kind == 'monthly':
        # A due day each month and a lead-in: the page shows it lead_days
        # before the due day, and keeps it open past the due day until done.
        due = _int(rec.get('due'), 'due day', -7, 31)
        if due == 0:
            raise ValueError('due day must be a day of the month or counted from its end')
        lead = rec.get('lead_days', DEFAULT_LEAD_DAYS)
        return {'type': 'monthly', 'due': due, 'lead_days': _int(lead, 'lead days', 0, 27)}
    if kind == 'window':
        # Older monthly shape, kept so existing items and older pages still save.
        start = _int(rec.get('from'), 'window start', -7, 28)
        if start == 0:
            raise ValueError('window start must be a day of the month or counted from its end')
        return {'type': 'window', 'from': start, 'to': _int(rec.get('to'), 'window end', 1, 31)}
    raise ValueError('recurrence type must be interval, daily, monthly, window or once')


def clean_item_fields(item):
    """The editable fields of an item, validated. Raises ValueError."""
    if not isinstance(item, dict):
        raise ValueError('item must be an object')
    name = _text(item.get('name'), 'name', 120)
    if not name:
        raise ValueError('name is required')
    since = item.get('since') or None
    if since is not None:
        since = _date(since)
    return {
        'name': name,
        'area': _text(item.get('area'), 'area', 40),
        'notes': _text(item.get('notes'), 'notes', 2000),
        'recurrence': clean_recurrence(item.get('recurrence')),
        'since': since,
    }


# Spaces: a separate list inside the same checklist, for a body of work that
# would distract from everyday items (e.g. a company). The main list shows each
# space as one row; opening it shows only its items. Everything else (items,
# recurrence, check-offs, OBE, sharing, history) is the same code as before:
# an item simply carries `space`. doc['spaces'] holds
#   {id, name, description, links, archived, created_at}
MAX_LINKS = 10
MAX_IMPORT = 200
STATUSES = ('in_progress', 'waiting')
CODE_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9.\-]{0,11}$')
ITEM_EXTRAS = ('space', 'code', 'status', 'waiting_on', 'links')


def clean_links(links):
    if links is None:
        return []
    if not isinstance(links, list):
        raise ValueError('links must be a list')
    if len(links) > MAX_LINKS:
        raise ValueError(f'at most {MAX_LINKS} links')
    out = []
    for link in links:
        if not isinstance(link, dict):
            raise ValueError('each link needs a label and an address')
        url = _text(link.get('url'), 'link address', 500)
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ('http', 'https') or not parts.netloc or any(c.isspace() for c in url):
            raise ValueError('links must be http or https addresses')
        out.append({'label': _text(link.get('label'), 'link label', 80) or parts.netloc, 'url': url})
    return out


def clean_item_extras(item):
    """The optional fields present in a POSTed item, validated one by one.
    Only keys that were sent come back, so an older page saving an item
    never wipes fields it doesn't know about."""
    out = {}
    if 'space' in item:
        space = item['space'] or None
        if space is not None and not isinstance(space, str):
            raise ValueError('space must be an id')
        out['space'] = space
    if 'code' in item:
        code = _text(item['code'], 'code', 12)
        if code and not CODE_RE.match(code):
            raise ValueError('code can only have letters, digits, dots and dashes')
        out['code'] = code
    if 'status' in item:
        status = item['status'] or None
        if status == 'todo':
            status = None
        if status is not None and status not in STATUSES:
            raise ValueError('status must be to do, in progress or waiting')
        out['status'] = status
    if 'waiting_on' in item:
        out['waiting_on'] = _text(item['waiting_on'], 'waiting on', 120)
    if 'links' in item:
        out['links'] = clean_links(item['links'])
    return out


def _settle_item(doc, item):
    """Cross-field rules, after an item's fields are merged. Raises ValueError."""
    for key in ITEM_EXTRAS:            # empty optional fields are left off
        if key in item and item[key] in (None, '', []):
            del item[key]
    space = item.get('space')
    if space is not None and not any(sp['id'] == space for sp in doc['spaces']):
        raise ValueError('Unknown space')
    if item['recurrence']['type'] != 'once':
        if item.get('status'):
            raise ValueError('Only one-offs can have a status')
    if item.get('status') != 'waiting':
        item.pop('waiting_on', None)
    code = item.get('code')
    if code:
        same = [i for i in doc['items'] if i is not item and i.get('id') != item.get('id')
                and i.get('space') == space and (i.get('code') or '').lower() == code.lower()]
        if same:
            raise ValueError(f'Code {code} is already used by "{same[0]["name"]}"')


def _close_one_off(item):
    item.pop('status', None)
    item.pop('waiting_on', None)


def _check_off(item):
    at = _now_iso()
    item['done'].append(at)
    if item['recurrence']['type'] == 'once':
        item['archived'] = True     # a one-off is finished once it's done
        _close_one_off(item)
    return at


def _take_back(item, at):
    item['done'].remove(at)
    if at not in item['done'] and at in (item.get('done_by') or {}):
        del item['done_by'][at]
        if not item['done_by']:
            del item['done_by']
    if item['recurrence']['type'] == 'once' and not item['done']:
        item['archived'] = False    # undoing a one-off brings it back


def _done_by(item, at):
    """The email of the person who checked it off at `at`; None = the item's owner."""
    return ((item.get('done_by') or {}).get(at) or {}).get('email')


NOT_YOURS_TO_CHECK = "You can't check this off. It may not be shared with you any more"


def _sharer(user, sub):
    """Whose list a shared item is on, as a user. Raises ValueError unless
    this user said yes to seeing their items and both still use the checklist
    (this user's own access is checked before any tool runs)."""
    if not isinstance(sub, str) or not USER_KEY_RE.match(sub) or sub == user['sub']:
        raise ValueError(NOT_YOURS_TO_CHECK)
    (doc, _), inbox = _at_once(lambda: load_checklist(user), lambda: _read(inbox_key(user['email']))[0] or {})
    entry = (inbox.get('from') or {}).get(sub)
    if doc['share_from'].get(sub) != 'shown' or not entry or not still_shares(entry['email'].lower()):
        raise ValueError(NOT_YOURS_TO_CHECK)
    # role: only matters for copying the owner's old single-user file, long done by now
    return {'email': entry['email'], 'sub': sub, 'name': entry['name'], 'role': 'member'}


def shared_check_off(user, body):
    """Check off someone else's item, or take back one's own check-off
    (actions shared_done and shared_undo). It's saved in the sharer's file, and
    that file, not the copy in the inbox, says whether it's allowed. Nothing
    of the sharer's is returned."""
    sharer = _sharer(user, body.get('from'))
    key = checklist_key(sharer)
    for _ in range(SAVE_ATTEMPTS):
        doc, etag = load_checklist(sharer)
        item = next((i for i in doc['items'] if i.get('id') == body.get('item_id')), None)
        share = _shares(doc, item).get(user['email']) if item else None
        if not share or share.get('check') is not True or not _shared_copy(item, share, utcnow()):
            raise ValueError(NOT_YOURS_TO_CHECK)
        if body['action'] == 'shared_done':
            if item.get('archived') or item.get('obe_at'):
                raise ValueError('Already finished')
            if _now_iso() in item['done']:
                return              # someone checked it off this very second
            at = _check_off(item)
            item.setdefault('done_by', {})[at] = {'email': user['email'], 'name': user.get('name') or user['email']}
        else:
            # Only the latest one, and only if it's theirs.
            at = item['done'][-1] if item['done'] else None
            if not at or _done_by(item, at) != user['email']:
                raise ValueError('You can only undo your own check-off')
            _take_back(item, at)
        try:
            etag = _write(key, doc, etag)
        except ClientError as e:
            if not _is_conflict(e):
                raise
            continue
        try:
            share_saved(sharer, _recipients(doc), doc, etag)
        except Exception as e:      # it's saved; the copies catch up next time
            print(f"Checklist share error: {type(e).__name__}")
        return
    raise SaveConflict()


def _find_space(doc, space_id):
    space = next((sp for sp in doc['spaces'] if sp.get('id') == space_id), None)
    if not space:
        raise ValueError('Unknown space')
    return space


def clean_space_fields(space):
    if not isinstance(space, dict):
        raise ValueError('space must be an object')
    name = _text(space.get('name'), 'space name', 60)
    if not name:
        raise ValueError('space name is required')
    return {'name': name, 'description': _text(space.get('description'), 'description', 500),
            'links': clean_links(space.get('links'))}


def import_items(doc, space_id, entries):
    """Add or update one-offs in a space from a prepared list, matched by code.
    Never deletes. All entries are checked first: one bad entry refuses all."""
    _find_space(doc, space_id)
    if not isinstance(entries, list) or not entries:
        raise ValueError('items must be a non-empty list')
    if len(entries) > MAX_IMPORT:
        raise ValueError(f'at most {MAX_IMPORT} items per import')
    work = json.loads(json.dumps(doc))  # apply to a copy; swap in only if all are fine
    seen = set()
    for n, entry in enumerate(entries, 1):
        try:
            if not isinstance(entry, dict):
                raise ValueError('must be an object')
            fields = clean_item_extras({k: v for k, v in entry.items() if k in ITEM_EXTRAS and k != 'space'})
            code = fields.get('code') or ''
            if code:
                if code.lower() in seen:
                    raise ValueError(f'code {code} appears twice in this import')
                seen.add(code.lower())
            match = next((i for i in work['items'] if code and i.get('space') == space_id
                          and (i.get('code') or '').lower() == code.lower()), None)
            for key in ('name', 'area', 'notes'):
                if key in entry:
                    fields[key] = _text(entry[key], key, {'name': 120, 'area': 40, 'notes': 2000}[key])
            if 'due' in entry or 'remind_days' in entry:
                rec = {'type': 'once', 'due': entry.get('due') or None}
                if 'remind_days' in entry:
                    rec['remind_days'] = entry['remind_days']
                fields['recurrence'] = clean_recurrence(rec)
            if match is None:
                if not fields.get('name'):
                    raise ValueError('name is required')
                item = {'id': uuid.uuid4().hex[:12], 'name': fields['name'], 'area': '', 'notes': '',
                        'recurrence': {'type': 'once'}, 'since': None, **fields, 'space': space_id,
                        'done': [], 'archived': False, 'created_at': _now_iso()}
                work['items'].append(item)
            else:
                fields.pop('code', None)   # matched without regard to case: keep the stored spelling
                if match['recurrence']['type'] != 'once' and ('recurrence' in fields or fields.get('status')):
                    raise ValueError('only one-offs take a due date or a status')
                if 'name' in fields and not fields['name']:
                    raise ValueError('name is required')
                item = match
                item.update(fields)
            _settle_item(work, item)
        except ValueError as e:
            label = entry.get('code') or entry.get('name') if isinstance(entry, dict) else None
            raise ValueError(f'Item {n}{f" ({label})" if label else ""}: {e}') from e
    doc['items'] = work['items']


def _find_item(doc, item_id):
    item = next((i for i in doc['items'] if i.get('id') == item_id), None)
    if not item:
        raise ValueError('Unknown item')
    return item


def apply_checklist_action(doc, body):
    """Mutate the checklist doc for one POSTed action. Raises ValueError on bad input.

    """
    action = body.get('action')

    if action == 'share_from':
        # The recipient's choice about one sharer: see their items, or not.
        sub, choice = body.get('from'), body.get('choice')
        if not isinstance(sub, str) or not USER_KEY_RE.match(sub) or choice not in ('shown', 'blocked', None):
            raise ValueError('share_from needs from and a choice of shown or blocked')
        chosen = doc.setdefault('share_from', {})
        chosen.pop(sub, None)
        if choice:
            if len(chosen) >= MAX_SHARE_FROM:
                raise ValueError('Too many people to remember; unblock someone first')
            chosen[sub] = choice
        return

    if action == 'save_item':
        fields = clean_item_fields(body.get('item'))
        item_id = (body.get('item') or {}).get('id')
        if 'share' in (body.get('item') or {}):
            fields['share'] = clean_share(body['item']['share'])
            # Contacts carry no names from the invite list: a name would show who's a member.
            remember_contacts(doc, [sh['email'] for sh in fields['share']], {})
        fields.update(clean_item_extras(body.get('item')))
        if item_id:
            existing = _find_item(doc, item_id)
            for dropped in ('minutes', 'energy'):  # fields removed in Dec 2026
                existing.pop(dropped, None)
            existing.update(fields)
            _settle_item(doc, existing)
        else:
            item = {'id': uuid.uuid4().hex[:12], **fields, 'done': [],
                    'archived': False, 'created_at': _now_iso()}
            _settle_item(doc, item)
            doc['items'].append(item)

    elif action == 'done':
        item = _find_item(doc, body.get('item_id'))
        _check_off(item)

    elif action == 'undo_done':
        # Takes back one completion (the toast's Undo), matched exactly.
        item = _find_item(doc, body.get('item_id'))
        if body.get('at') not in item['done']:
            raise ValueError('That completion is not in the history')
        _take_back(item, body.get('at'))

    elif action == 'obe':
        # Let a one-off go ("overtaken by events"), or take that back.
        item = _find_item(doc, body.get('item_id'))
        if item['recurrence']['type'] != 'once':
            raise ValueError('Only one-offs can be marked OBE')
        if body.get('obe') is False:
            item.pop('obe_at', None)
            item['archived'] = False
        else:
            item['obe_at'] = _now_iso()
            item['archived'] = True
            _close_one_off(item)

    elif action == 'archive':
        archived = body.get('archived')
        if not isinstance(archived, bool):
            raise ValueError('archived must be true or false')
        item = _find_item(doc, body.get('item_id'))
        item['archived'] = archived
        if not archived:
            item.pop('obe_at', None)    # back in play, so no longer OBE

    elif action == 'delete_item':
        item = _find_item(doc, body.get('item_id'))
        doc['items'].remove(item)

    elif action == 'save_space':
        space = body.get('space')
        fields = clean_space_fields(space)
        if 'share' in space:
            fields['share'] = clean_share(space['share'])
            remember_contacts(doc, [sh['email'] for sh in fields['share']], {})
        if space.get('id'):
            _find_space(doc, space['id']).update(fields)
        else:
            doc['spaces'].append({'id': 'sp_' + uuid.uuid4().hex[:10], **fields,
                                  'archived': False, 'created_at': _now_iso()})

    elif action == 'archive_space':
        archived = body.get('archived')
        if not isinstance(archived, bool):
            raise ValueError('archived must be true or false')
        _find_space(doc, body.get('space_id'))['archived'] = archived

    elif action == 'delete_space':
        space = _find_space(doc, body.get('space_id'))
        if any(i.get('space') == space['id'] for i in doc['items']):
            raise ValueError('Move or delete its items first')
        doc['spaces'].remove(space)

    elif action == 'import_items':
        import_items(doc, body.get('space_id'), body.get('items'))

    elif action == 'forget_contact':
        # Drop someone from the "shared with before" picks (items stay shared).
        email = str(body.get('email') or '').strip().lower()
        doc['contacts'] = [c for c in doc.get('contacts') or [] if c.get('email') != email]

    else:
        raise ValueError('Unknown action')


def handle_checklist(event, headers, user):
    """GET returns this user's list plus what's shared with them; POST applies one action."""
    def reply(status, body):
        return {'statusCode': status, 'headers': headers, 'body': json.dumps(body)}
    try:
        method = event['httpMethod']
        if method == 'GET':
            if (event.get('queryStringParameters') or {}).get('export'):
                return reply(200, load_checklist(user)[0])    # just this person's own file
            # The list and the shared inbox, read together.
            (doc, _), inbox = _at_once(lambda: load_checklist(user),
                                       lambda: _read(inbox_key(user['email']))[0] or {})
            return reply(200, checklist_response(user, doc, inbox))
        if method != 'POST':
            return reply(405, {'error': 'Method not allowed'})
        try:
            body = json.loads(event.get('body') or '{}')
        except json.JSONDecodeError:
            body = None
        if not isinstance(body, dict):
            return reply(400, {'error': 'Body must be a JSON object'})
        if body.get('action') == 'delete_all_data':
            if body.get('confirm') != DELETE_CONFIRM:
                return reply(400, {'error': f'Type "{DELETE_CONFIRM}" to confirm'})
            return reply(200, checklist_response(user, delete_checklist(user)))
        if body.get('action') in ('shared_done', 'shared_undo'):
            try:
                shared_check_off(user, body)
            except ValueError as e:
                return reply(400, {'error': str(e)})
            return reply(200, checklist_response(user, load_checklist(user)[0]))
        key = checklist_key(user)
        for _ in range(SAVE_ATTEMPTS):
            doc, etag = load_checklist(user)
            before = _recipients(doc)
            try:
                apply_checklist_action(doc, body)
            except ValueError as e:
                return reply(400, {'error': str(e)})
            try:
                etag = _write(key, doc, etag)
                break
            except ClientError as e:
                if not _is_conflict(e):
                    raise
        else:
            raise SaveConflict()
        if before or _recipients(doc):
            try:
                share_saved(user, before, doc, etag)
            except Exception as e:      # the list is saved; the copies catch up next time
                print(f"Checklist share error: {type(e).__name__}")
        return reply(200, checklist_response(user, doc))
    except SaveConflict:
        return reply(409, {'error': 'Busy saving, try again'})
    except Exception as e:
        print(f"Checklist error: {type(e).__name__}")
        return reply(500, {'error': 'Internal server error'})


def _handle_doc_tool(event, headers, label, load, save, apply):
    """GET returns the doc; POST applies one action and returns the new doc."""
    def reply(status, body):
        return {'statusCode': status, 'headers': headers, 'body': json.dumps(body)}
    try:
        method = event['httpMethod']
        if method == 'GET':
            return reply(200, load())
        if method != 'POST':
            return reply(405, {'error': 'Method not allowed'})
        try:
            body = json.loads(event.get('body') or '{}')
        except json.JSONDecodeError:
            body = None
        if not isinstance(body, dict):
            return reply(400, {'error': 'Body must be a JSON object'})
        doc = load()
        try:
            apply(doc, body)
        except ValueError as e:
            return reply(400, {'error': str(e)})
        save(doc)
        return reply(200, doc)
    except Exception as e:
        print(f"{label} error: {type(e).__name__}")
        return reply(500, {'error': 'Internal server error'})


# ---------------------------------------------------------------------------
# Fitness (/fitness)
#
# users/<sub>/fitness.json, one file per person:
#   activities  what can be logged: name, unit (reps | time | laps), body
#               areas, sides (left and right progress apart), an optional
#               endurance goal, and an optional ladder of steps, easiest
#               first, and an optional note, shown while logging. Each step has its "move up when" rule: sets x count.
#               `at` holds the current step: {"": id}, or {left, right}.
#               A step named "A / B / C" is a choice, settled on moving up.
#   sets        what was done, one entry per set: when, how many (time in
#               seconds), and the step it was done at. The step's name is
#               copied in, so moving up or renaming never rewrites history.
#   settings    group_min: sets this close together count as one activity;
#               levels_hidden: the "find your level" list was put away;
#               body_lb: their weight, only if they gave it
# The current step is the hardest one done for PROVEN_REPS clean reps: a set
# logged at a harder step raises it by itself. (Not for time or laps: there,
# only sets at the current step count toward its rule, and the person moves up.) Nothing lowers it but a
# baseline (or the editor), and a baseline only once the person confirms.
# A baseline is an ordinary set marked "strength" or "endurance"; the page
# measures from the latest one on.
# There are no workout sessions: the page groups sets by their times, and
# works out rest, strength, endurance and next targets from the same list.
# ---------------------------------------------------------------------------
FITNESS_UNITS = ('reps', 'time', 'laps')
FITNESS_AREAS = ('Shoulders', 'Chest', 'Biceps', 'Triceps', 'Forearms', 'Hands', 'Upper back', 'Lower back',
                 'Core', 'Glutes', 'Quads', 'Hamstrings', 'Calves')
MAX_ACTIVITIES, MAX_STEPS, MAX_SETS = 60, 30, 20000   # 20,000 sets stays under the lambda's 6 MB answer
PROVEN_REPS = 3         # clean reps for a harder step to count as someone's level (the page has the same)
MAX_COUNT = 86400       # reps, laps, or seconds in one set
FITNESS_ID_RE = re.compile(r'^[a-z0-9_-]{1,40}$')


# Shadowboxing goes up by rounds, then by shorter rest. The drills are rounds
# within every session, so they're a note, not steps.
BOX_STEPS = [('4 × 3:00, 60 sec rest', 4), ('5 × 3:00, 60 sec rest', 5), ('6 × 3:00, 60 sec rest', 6),
             ('6 × 3:00, 45 sec rest', 6), ('6 × 3:00, 30 sec rest', 6), ('6 × 3:00, 30 sec rest, faster and harder', 6)]
BOX_NOTE = 'Round 1: footwork. Round 2: straight punches. Round 3: combos. Round 4 and every extra round: flow.'
OLD_BOX_STEPS = ['Footwork', 'Straight punches', '3-punch combos', '4-punch combos', 'Flow']


def _starter(key, name, unit, areas, goal, steps=(), sides=False, sets=3, count=8):
    # A step is its name, or (name, sets) where the number of sets differs.
    steps = [(s, sets) if isinstance(s, str) else s for s in steps]
    steps = [{'id': f'{key}-{i + 1}', 'name': n, 'sets': k, 'count': count} for i, (n, k) in enumerate(steps)]
    at = {s: steps[0]['id'] for s in (('left', 'right') if sides else ('',))} if steps else {}
    return {'id': key, 'name': name, 'unit': unit, 'areas': list(areas), 'sides': sides, 'goal': goal,
            'steps': steps, 'at': at, 'stay': {}, 'paused': False}


def fitness_starters():
    """What a new file begins with. All of it can be edited or removed. Where
    the steps, rules and goals come from: docs/fitness-progressions.md."""
    return [
        _starter('pushup', 'Push-ups', 'reps', ('Chest', 'Triceps', 'Shoulders', 'Core'), 40,
                 ('Wall', 'Incline', 'Standard', 'Diamond', 'Decline', 'Weighted decline 10 lb')),
        _starter('squat', 'Squats', 'reps', ('Quads', 'Glutes', 'Hamstrings'), 50,
                 ('Assisted squat', 'Full squat', 'Split squat', 'Bulgarian split squat', 'Pistol to a chair',
                  'Pistol squat / Shrimp squat', 'Weighted pistol squat 10 lb')),
        _starter('gripper', 'Gripper', 'reps', ('Forearms', 'Hands'), 25,
                 ('Guide, 60 lb', 'Sport, 80 lb', 'Trainer, 100 lb', 'No. 0.5, 120 lb', 'No. 1, 140 lb', 'No. 1.5, 167.5 lb',
                  'No. 2, 195 lb', 'No. 2.5, 237.5 lb', 'No. 3, 280 lb'), sides=True, count=12),
        {**_starter('shadowboxing', 'Shadowboxing', 'time', ('Shoulders', 'Core', 'Calves'), 1080, BOX_STEPS, count=180),
         'note': BOX_NOTE},
        _starter('swimming', 'Swimming', 'laps', ('Upper back', 'Shoulders', 'Core', 'Quads', 'Calves'), 120),
    ]


def fitness_library():
    """Common exercises to add with one tap. Sent to the page, never stored
    until someone adds one."""
    return [
        _starter('pullup', 'Pull-ups', 'reps', ('Upper back', 'Biceps', 'Forearms'), 15,
                 ('Scapular pull-up', 'Arch hang', 'Negative pull-up', 'Pull-up', 'Weighted 10 lb')),
        _starter('row', 'Rows', 'reps', ('Upper back', 'Biceps', 'Shoulders'), 20,
                 ('Vertical row', 'Incline row', 'Horizontal row', 'Wide row', 'Weighted 10 lb')),
        _starter('dip', 'Dips', 'reps', ('Triceps', 'Chest', 'Shoulders'), 20,
                 ('Negative dip', 'Full dip', 'Weighted 10 lb')),
        _starter('hinge', 'Hip hinges', 'reps', ('Hamstrings', 'Glutes', 'Lower back'), 20,
                 ('Two-leg deadlift, no weight', 'Single-leg deadlift, no weight', 'Weighted single-leg deadlift 10 lb')),
        _starter('nordic', 'Nordic curls', 'reps', ('Hamstrings',), 15, ('Assisted Nordic curl', 'Nordic curl')),
        _starter('legraise', 'Leg raises', 'reps', ('Core',), 20,
                 ('Lying knee tuck', 'Hanging knee raise', 'Hanging leg raise')),
        _starter('calfraise', 'Calf raises', 'reps', ('Calves',), 25,
                 ('Both legs', 'One leg', 'One leg, weighted 10 lb'), count=15),
        _starter('plank', 'Plank', 'time', ('Core',), 120),
    ]


# About how much of your body weight each version moves, in percent. A pair is
# for legs: [percent on each working leg, how much of any added pounds that leg
# takes]. 'weighted' is what added pounds go on top of when the version isn't
# named. For grippers, {'lb': pounds a normal hold takes to close it}, not
# the rating in its name; 'weighted' is that share, for a gripper that isn't
# listed. None: no fair number, so no weight is shown (assisted versions, and
# parts of a lift). Along an activity's steps the weight never goes down
# (tested). Which are measured and which estimated:
# docs/fitness-progressions.md. Sent to the page, never stored; a step's own
# `body` percent comes first.
FITNESS_LOADS = [
    {'Wall': 20, 'Incline': 41, 'Standard': 64, 'Diamond': 64, 'Decline': 74, 'weighted': 64},
    {'Assisted squat': None, 'Full squat': [45, 0.5], 'Split squat': [65, 0.7], 'Bulgarian split squat': [80, 0.85],
     'Pistol to a chair': [95, 1], 'Pistol squat': [95, 1], 'Shrimp squat': [95, 1], 'weighted': [45, 0.5]},
    {'Scapular pull-up': None, 'Arch hang': None, 'Negative pull-up': None, 'Pull-up': 95, 'weighted': 95},
    {'Vertical row': 20, 'Incline row': 40, 'Horizontal row': 60, 'Wide row': 60, 'weighted': 60},
    {'Negative dip': None, 'Full dip': 95, 'weighted': 95},
    {'Two-leg deadlift, no weight': [35, 0.5], 'Single-leg deadlift, no weight': [85, 1], 'weighted': [35, 0.5]},
    {'Assisted Nordic curl': None, 'Nordic curl': [45, 0.5], 'weighted': [45, 0.5]},
    {'Lying knee tuck': 30, 'Hanging knee raise': 30, 'Hanging leg raise': 30},
    {'Both legs': [50, 0.5], 'One leg': [95, 1], 'weighted': [95, 1]},
    {'Guide, 60 lb': {'lb': 40}, 'Sport, 80 lb': {'lb': 55}, 'Trainer, 100 lb': {'lb': 80}, 'No. 0.5, 120 lb': {'lb': 100},
     'No. 1, 140 lb': {'lb': 115}, 'No. 1.5, 167.5 lb': {'lb': 130}, 'No. 2, 195 lb': {'lb': 155}, 'No. 2.5, 237.5 lb': {'lb': 190},
     'No. 3, 280 lb': {'lb': 220}, 'weighted': {'rated': 0.8}},
]


def fitness_key(user):
    return user_doc_key(user).rsplit('/', 1)[0] + '/fitness.json'


def _update_boxing(raw):
    """Files saved before December 30, 2026 have the drills as shadowboxing's
    steps. Swap in the rounds-and-rest steps, unless the person changed them,
    and put what was logged at step 1. Each set keeps its drill as `drill`."""
    box = next((a for a in raw.get('activities', []) if a['id'] == 'shadowboxing'), None)
    if not box or [s['name'] for s in box['steps']] != OLD_BOX_STEPS:
        return
    new = next(a for a in fitness_starters() if a['id'] == 'shadowboxing')
    box.update(steps=new['steps'], at=new['at'], stay={}, note=box.get('note') or BOX_NOTE)
    for s in raw.get('sets', []):
        if s['activity'] == 'shadowboxing' and s.get('step'):
            s.update(drill=s.get('step_name', ''), step=new['steps'][0]['id'], step_name=new['steps'][0]['name'])


def _fitness_doc(raw):
    raw = raw if isinstance(raw, dict) else {}
    _update_boxing(raw)
    settings = raw.get('settings') if isinstance(raw.get('settings'), dict) else {}
    return {'version': 1, 'activities': raw['activities'] if 'activities' in raw else fitness_starters(),
            'sets': raw.get('sets', []), 'settings': {'group_min': 10, **settings}, 'metadata': raw.get('metadata', {})}


def load_fitness(user):
    """(doc, etag) for this user; etag None = not saved yet."""
    raw, etag = _read(fitness_key(user))
    return _fitness_doc(raw), etag


def _flag(value, name):
    if not isinstance(value, bool):
        raise ValueError(f'{name} must be true or false')
    return value


def _set_time(value):
    """When a set was finished, as UTC. Empty means now (this clock's)."""
    if value in (None, ''):
        return utcnow().replace(microsecond=0)
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('at must be an ISO time')
    try:
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if t.tzinfo:
            t = t.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        raise ValueError('at must be an ISO time') from None
    if t > utcnow() + timedelta(minutes=5):
        raise ValueError("That time hasn't happened yet")
    if t.year < 1970:
        raise ValueError('That time is too long ago')
    return t.replace(microsecond=0)


def _find(rows, row_id, what):
    found = next((r for r in rows if r['id'] == row_id), None) if isinstance(row_id, str) else None
    if not found:
        raise ValueError(f'{what} not found')
    return found


def _sides(activity):
    return ('left', 'right') if activity['sides'] else ('',)


def _side(activity, value):
    value = value or ''
    if value not in _sides(activity):
        raise ValueError('Choose left or right' if activity['sides'] else 'This activity has no sides')
    return value


def _set_fields(activity, raw):
    """The amounts and note of one set."""
    out = {'n': _int(raw.get('n'), {'reps': 'Reps', 'time': 'Time', 'laps': 'Laps'}[activity['unit']], 0, MAX_COUNT)}
    if activity['unit'] == 'laps' and raw.get('secs') is not None:
        out['secs'] = _int(raw['secs'], 'Time', 1, MAX_COUNT)
    note = _text(raw.get('note'), 'Note', 500)
    if note:
        out['note'] = note
    return out


def _body_share(raw):
    """A step's own share of body weight, if the person gave one."""
    return {} if raw.get('body') is None else {'body': _int(raw['body'], 'Share of your weight', 1, 200)}


def clean_activity(raw, old=None):
    """One checked activity from the editor. Steps keep their ids, so sets
    logged at them and the current step still match after an edit."""
    if not isinstance(raw, dict):
        raise ValueError('activity must be an object')
    name = _text(raw.get('name'), 'Name', 60)
    if not name:
        raise ValueError('Give it a name')
    unit = raw.get('unit')
    if unit not in FITNESS_UNITS:
        raise ValueError('Choose reps, time or laps')
    areas = raw.get('areas') or []
    if not isinstance(areas, list) or any(a not in FITNESS_AREAS for a in areas):
        raise ValueError('Unknown body area')
    out = {'name': name, 'unit': unit, 'areas': [a for a in FITNESS_AREAS if a in areas],
           'sides': _flag(raw.get('sides', False), 'sides'), 'paused': _flag(raw.get('paused', False), 'paused'),
           'goal': None if raw.get('goal') is None else _int(raw['goal'], 'Endurance goal', 1, MAX_COUNT)}
    note = _text(raw.get('note'), 'Note', 500)
    if note:
        out['note'] = note
    steps, seen = raw.get('steps') or [], set()
    if not isinstance(steps, list) or len(steps) > MAX_STEPS:
        raise ValueError(f'At most {MAX_STEPS} steps')
    out['steps'] = []
    for s in steps:
        if not isinstance(s, dict):
            raise ValueError('Each step must be an object')
        step_name = _text(s.get('name'), 'Step name', 120)
        if not step_name:
            raise ValueError('Give each step a name')
        sid = s.get('id') or 'st_' + uuid.uuid4().hex[:8]
        if not isinstance(sid, str) or not FITNESS_ID_RE.match(sid) or sid in seen:
            raise ValueError('Bad step id')
        seen.add(sid)
        out['steps'].append({'id': sid, 'name': step_name, 'sets': _int(s.get('sets'), 'Sets', 1, 100),
                             'count': _int(s.get('count'), 'Count', 1, MAX_COUNT), **_body_share(s)})
    # The current step, per side: as sent, else as it was, else the first.
    at, was = raw.get('at') if isinstance(raw.get('at'), dict) else {}, (old or {}).get('at', {})
    ids = [s['id'] for s in out['steps']]
    out['at'] = {side: next((v for v in (at.get(side), was.get(side)) if v in ids), ids[0])
                 for side in _sides(out)} if ids else {}
    out['stay'] = {k: v for k, v in (old or {}).get('stay', {}).items() if out['at'].get(k) == v}
    return out


def _log_set(doc, body):
    a = _find(doc['activities'], body.get('activity'), 'Activity')
    if len(doc['sets']) >= MAX_SETS:
        raise ValueError(f'This file is full ({MAX_SETS} sets). Download it, then remove some.')
    side = _side(a, body.get('side'))
    entry = {'id': 'set_' + uuid.uuid4().hex[:12], 'activity': a['id'], 'at': _set_time(body.get('at')).isoformat() + 'Z',
             **_set_fields(a, body)}
    if side:
        entry['side'] = side
    if body.get('baseline') is not None:
        if body['baseline'] not in ('strength', 'endurance'):
            raise ValueError('Unknown kind of baseline')
        entry['baseline'] = body['baseline']
    _at_step(doc, a, entry, body.get('step') or a['at'].get(side), body.get('as'))
    doc['sets'].append(entry)
    doc['sets'].sort(key=lambda s: s['at'])   # stable: same-second sets stay in the order logged


def _at_step(doc, a, entry, step_id, choice=None):
    """Put a set at a step (`choice`: which one, for an "A / B / C" step), and
    raise the person's level if that's harder and there were enough clean
    reps. A set from before their latest strength baseline doesn't."""
    ids = [s['id'] for s in a['steps']]
    if step_id not in ids:
        return
    i, side = ids.index(step_id), entry.get('side', '')
    name = a['steps'][i]['name']
    if choice is not None:
        if choice not in [c.strip() for c in name.split(' / ')]:
            raise ValueError('Unknown step')
        name = choice
    entry.update(step=step_id, step_name=name)
    proven = entry['n'] >= PROVEN_REPS if a['unit'] == 'reps' else entry.get('baseline') == 'strength'
    if not proven or i <= ids.index(a['at'][side]):
        return
    if any(s.get('baseline') == 'strength' and s['activity'] == a['id'] and s.get('side', '') == side and s['at'] > entry['at']
           for s in doc['sets']):
        return
    a['steps'][i]['name'] = name
    a['at'][side] = step_id
    a['stay'].pop(side, None)


def _baseline(doc, body):
    """Measure again: strength ({step, as, n}), endurance ({step, as, n, secs}),
    or both. `lower` says the person agreed to a lower level."""
    a = _find(doc['activities'], body.get('activity'), 'Activity')
    side = _side(a, body.get('side'))
    parts = [(k, body[k]) for k in ('strength', 'endurance') if body.get(k) is not None]
    if not parts or any(not isinstance(p, dict) for _, p in parts):
        raise ValueError('Fill in strength, endurance or both')
    if body.get('strength') is not None:
        ids = [s['id'] for s in a['steps']]
        step = body['strength'].get('step')
        if step not in ids:
            raise ValueError('Pick the hardest version you can do')
        n = _set_fields(a, body['strength'])['n']
        if a['unit'] == 'reps' and n < PROVEN_REPS:
            raise ValueError(f'A version counts from {PROVEN_REPS} clean reps. Pick the easier one.')
        if ids.index(step) < ids.index(a['at'][side]):
            if body.get('lower') is not True:
                raise ValueError('That would lower your level. Confirm it first.')
            a['at'][side] = step
            a['stay'].pop(side, None)
    for kind, p in parts:
        _log_set(doc, {**{k: p.get(k) for k in ('step', 'as', 'n', 'secs')},
                       'activity': a['id'], 'side': side, 'baseline': kind})


def _move_up(doc, body):
    """To the next step, keeping the count rule when a new one is added at the
    end. `from` is the step the page showed, so a repeated tap can't skip one."""
    a = _find(doc['activities'], body.get('activity'), 'Activity')
    side = _side(a, body.get('side'))
    i = next((i for i, s in enumerate(a['steps']) if s['id'] == a['at'].get(side)), None)
    if i is None or a['steps'][i]['id'] != body.get('from'):
        raise ValueError('That step has already changed. Reload to see it.')
    to = _text(body.get('to'), 'Step name', 120)
    if i + 1 < len(a['steps']):
        if to:
            a['steps'][i + 1]['name'] = to
    else:
        if not to:
            raise ValueError('Name the next step')
        if len(a['steps']) >= MAX_STEPS:
            raise ValueError(f'At most {MAX_STEPS} steps')
        a['steps'].append({**a['steps'][i], 'id': 'st_' + uuid.uuid4().hex[:8], 'name': to})
    a['at'][side] = a['steps'][i + 1]['id']
    a['stay'].pop(side, None)


def _set_next(doc, body):
    """The person's own next step, put right after their current one. The
    steps that were there stay, after it. `up` also moves them to it."""
    a = _find(doc['activities'], body.get('activity'), 'Activity')
    side = _side(a, body.get('side'))
    i = next((i for i, s in enumerate(a['steps']) if s['id'] == a['at'].get(side)), None)
    if i is None or a['steps'][i]['id'] != body.get('from'):
        raise ValueError('That step has already changed. Reload to see it.')
    name = _text(body.get('name'), 'Step name', 120)
    if not name:
        raise ValueError('Name the next step')
    if len(a['steps']) >= MAX_STEPS:
        raise ValueError(f'At most {MAX_STEPS} steps')
    step = {'id': 'st_' + uuid.uuid4().hex[:8], 'name': name, 'sets': _int(body.get('sets'), 'Sets', 1, 20),
            'count': _int(body.get('count'), 'Count', 1, MAX_COUNT), **_body_share(body)}
    a['steps'].insert(i + 1, step)
    if _flag(body.get('up', False), 'up'):
        a['at'][side] = step['id']
        a['stay'].pop(side, None)


def apply_fitness_action(doc, body):
    action = body.get('action')
    if action == 'log':
        _log_set(doc, body)
    elif action == 'edit_set':
        s = _find(doc['sets'], body.get('id'), 'Set')
        a = _find(doc['activities'], s['activity'], 'Activity')
        for k in ('n', 'secs', 'note'):
            s.pop(k, None)
        s.update(_set_fields(a, body))
        if body.get('at'):
            s['at'] = _set_time(body['at']).isoformat() + 'Z'
        if body.get('step'):
            _at_step(doc, a, s, body['step'], body.get('as'))
        if body.get('at'):
            doc['sets'].sort(key=lambda x: x['at'])
    elif action == 'delete_set':
        doc['sets'].remove(_find(doc['sets'], body.get('id'), 'Set'))
    elif action == 'baseline':
        _baseline(doc, body)
    elif action == 'move_up':
        _move_up(doc, body)
    elif action == 'set_next':
        _set_next(doc, body)
    elif action == 'stay':
        a = _find(doc['activities'], body.get('activity'), 'Activity')
        side = _side(a, body.get('side'))
        if side not in a['at']:
            raise ValueError('This activity has no steps')
        if _flag(body.get('on', True), 'on'):
            a['stay'][side] = a['at'][side]
        else:
            a['stay'].pop(side, None)
    elif action == 'save_activity':
        raw = body.get('activity')
        aid = raw.get('id') if isinstance(raw, dict) else None
        if aid:
            old = _find(doc['activities'], aid, 'Activity')
            new = clean_activity(raw, old)
            used = [s for s in doc['sets'] if s['activity'] == aid]
            if used and (new['unit'] != old['unit'] or new['sides'] != old['sides']):
                raise ValueError("What it counts, and left and right, can't change once sets are logged")
            old.pop('note', None)       # sent empty: removed
            old.update(new)
        else:
            if len(doc['activities']) >= MAX_ACTIVITIES:
                raise ValueError(f'At most {MAX_ACTIVITIES} activities')
            doc['activities'].append({'id': 'act_' + uuid.uuid4().hex[:8], **clean_activity(raw)})
    elif action == 'delete_activity':
        a = _find(doc['activities'], body.get('id'), 'Activity')
        if any(s['activity'] == a['id'] for s in doc['sets']):
            raise ValueError('It has sets logged. Pause it instead, and its history stays.')
        doc['activities'].remove(a)
    elif action == 'settings':
        if body.get('levels_hidden') is not None:
            doc['settings']['levels_hidden'] = _flag(body['levels_hidden'], 'levels_hidden')
        elif 'body_lb' in body:      # optional: null forgets it
            doc['settings'].pop('body_lb', None)
            if body['body_lb'] is not None:
                doc['settings']['body_lb'] = _int(body['body_lb'], 'Your weight', 50, 1000)
        else:
            doc['settings']['group_min'] = _int(body.get('group_min'), 'Minutes', 1, 120)
    else:
        raise ValueError('Unknown action')


def handle_fitness(event, headers, user):
    """GET returns this person's file; POST applies one action and returns it."""
    def reply(status, body):
        return {'statusCode': status, 'headers': headers, 'body': json.dumps(body)}
    try:
        method = event['httpMethod']
        if method == 'GET':
            doc = load_fitness(user)[0]
            if (event.get('queryStringParameters') or {}).get('export'):
                return reply(200, doc)
            return reply(200, {**doc, 'me': user['email'], 'library': fitness_library(), 'loads': FITNESS_LOADS})
        if method != 'POST':
            return reply(405, {'error': 'Method not allowed'})
        try:
            body = json.loads(event.get('body') or '{}')
        except json.JSONDecodeError:
            body = None
        if not isinstance(body, dict):
            return reply(400, {'error': 'Body must be a JSON object'})
        wipe = body.get('action') == 'delete_all_data'
        if wipe and body.get('confirm') != DELETE_CONFIRM:
            return reply(400, {'error': f'Type "{DELETE_CONFIRM}" to confirm'})
        for _ in range(SAVE_ATTEMPTS):
            doc, etag = load_fitness(user)
            if wipe:
                doc = _fitness_doc({'metadata': {'reset_at': _now_iso()}})
            else:
                try:
                    apply_fitness_action(doc, body)
                except ValueError as e:
                    return reply(400, {'error': str(e)})
            try:
                _write(fitness_key(user), doc, etag)
                return reply(200, {**doc, 'me': user['email'], 'library': fitness_library(), 'loads': FITNESS_LOADS})
            except ClientError as e:
                if not _is_conflict(e):
                    raise
        return reply(409, {'error': 'Busy saving, try again'})
    except Exception as e:
        print(f"Fitness error: {type(e).__name__}")
        return reply(500, {'error': 'Internal server error'})


# ---------------------------------------------------------------------------
# Energy check-in (/energy)
#
# energy_data.json in the private bucket: a list of check-ins, oldest first.
#   id, at (UTC ISO, set here: no backdating), step (-2..+2 compared to the
#   check-in before), flow (bool, kept beside the step, not merged into it),
#   note, texture (both optional), anchor (true on the very first one)
# The very first check-in is the 0 anchor, so its step is stored as 0. The
# running total is the sum of all steps, uncapped. Check-ins can be deleted
# but not edited. UTC timestamps line up with checklist completions.
# Each check-in also stores `total`, the running total after it, and the doc
# keeps the latest as `total`, so nothing has to add up the whole history:
# a check-in adds its step, a delete takes its step off the ones after it.
# GET ?view=summary returns just the total and the last check-in.
# ---------------------------------------------------------------------------
ENERGY_FILE = 'energy_data.json'


def _retotal(checkins, start=0):
    """Refill `total` on check-ins from index start on."""
    t = checkins[start - 1]['total'] if start else 0
    for c in checkins[start:]:
        t += c['step']
        c['total'] = t
    return t


def get_energy_doc():
    doc = _get_json(ENERGY_FILE, {})
    checkins = doc.get('checkins', [])
    if any('total' not in c for c in checkins):
        _retotal(checkins)          # files from before totals were stored
    return {'version': 1, 'checkins': checkins, 'total': checkins[-1]['total'] if checkins else None,
            'metadata': doc.get('metadata', {})}


def energy_summary(doc):
    return {'total': doc['total'], 'last': doc['checkins'][-1] if doc['checkins'] else None,
            'count': len(doc['checkins'])}


def save_energy_doc(doc):
    doc['metadata']['last_updated'] = _now_iso()
    s3.put_object(Bucket=BUCKET_NAME, Key=ENERGY_FILE,
                  Body=json.dumps(doc, separators=(',', ':')), ContentType='application/json')


def apply_energy_action(doc, body):
    """Mutate the energy doc for one POSTed action. Raises ValueError on bad input."""
    action = body.get('action')

    if action == 'checkin':
        flow = body.get('flow', False)
        if not isinstance(flow, bool):
            raise ValueError('flow must be true or false')
        first = not doc['checkins']
        step = 0 if first else _int(body.get('step'), 'step', -2, 2)
        entry = {'id': uuid.uuid4().hex[:12], 'at': _now_iso(), 'step': step, 'flow': flow,
                 'note': _text(body.get('note'), 'note', 1000),
                 'texture': _text(body.get('texture'), 'texture', 1000)}
        if first:
            entry['anchor'] = True
        entry['total'] = (0 if first else doc['checkins'][-1]['total']) + step
        doc['checkins'].append(entry)
        doc['total'] = entry['total']

    elif action == 'delete':
        entry = next((c for c in doc['checkins'] if c.get('id') == body.get('id')), None)
        if not entry:
            raise ValueError('Unknown check-in')
        i = doc['checkins'].index(entry)
        doc['checkins'].pop(i)
        doc['total'] = _retotal(doc['checkins'], i) if doc['checkins'] else None

    else:
        raise ValueError('Unknown action')


def handle_energy(event, headers):
    # Asked for only by pages opened before Energy kept its own copy of this.
    if event['httpMethod'] == 'GET' and (event.get('queryStringParameters') or {}).get('view') == 'summary':
        return _handle_doc_tool(event, headers, 'Energy', lambda: energy_summary(get_energy_doc()), None, None)
    return _handle_doc_tool(event, headers, 'Energy', get_energy_doc,
                            save_energy_doc, apply_energy_action)


def handle_post_request(body, headers):
    """Handle POST requests to add new data"""

    data_type = body.get('type')
    data = body.get('data')

    if not data_type or not data:
        return {
            'statusCode': 400,
            'headers': headers,
            'body': json.dumps({'error': 'Missing type or data'})
        }

    # Validate data type
    valid_types = ['interactions', 'value_statements', 'decisions']
    if data_type not in valid_types:
        return {
            'statusCode': 400,
            'headers': headers,
            'body': json.dumps({'error': f'Invalid data type. Must be one of: {valid_types}'})
        }

    # Validate data structure
    validation_error = validate_data(data_type, data)
    if validation_error:
        return {
            'statusCode': 400,
            'headers': headers,
            'body': json.dumps({'error': validation_error})
        }

    # Add timestamp
    data['created_at'] = utcnow().isoformat()

    # Save to S3
    try:
        existing_data = get_existing_data()
        existing_data[data_type].append(data)
        save_data_to_s3(existing_data)

        return {
            'statusCode': 200,
            'headers': headers,
            'body': json.dumps({
                'message': 'Data saved successfully',
                'id': data.get(f'{data_type[:-1]}_id') or data.get('selection_id') or data.get('value_id')
            })
        }

    except Exception as e:
        print(f"Error saving data: {type(e).__name__}")
        return {
            'statusCode': 500,
            'headers': headers,
            'body': json.dumps({'error': 'Failed to save data'})
        }

def handle_get_request(event, headers):
    """Handle GET requests to retrieve data"""

    query_params = event['queryStringParameters'] or {}
    data_type = query_params.get('type')

    try:
        existing_data = get_existing_data()

        if data_type:
            # Return specific data type
            valid_types = ['interactions', 'value_statements', 'decisions']
            if data_type not in valid_types:
                return {
                    'statusCode': 400,
                    'headers': headers,
                    'body': json.dumps({'error': f'Invalid data type. Must be one of: {valid_types}'})
                }

            return {
                'statusCode': 200,
                'headers': headers,
                'body': json.dumps({
                    'type': data_type,
                    'data': existing_data.get(data_type, [])
                })
            }
        else:
            # Return all data
            return {
                'statusCode': 200,
                'headers': headers,
                'body': json.dumps(existing_data)
            }

    except Exception as e:
        print(f"Error retrieving data: {type(e).__name__}")
        return {
            'statusCode': 500,
            'headers': headers,
            'body': json.dumps({'error': 'Failed to retrieve data'})
        }

def get_existing_data():
    """Retrieve existing data from S3 or return empty structure"""

    try:
        debug_log(f"Attempting to get object from S3 bucket: {BUCKET_NAME}, key: {DATA_FILE}")
        response = s3.get_object(Bucket=BUCKET_NAME, Key=DATA_FILE)
        existing_data = json.loads(response['Body'].read().decode('utf-8'))
        debug_log("Successfully retrieved existing data from S3")
    except ClientError as e:
        if e.response['Error']['Code'] == 'NoSuchKey':
            debug_log(f"File {DATA_FILE} doesn't exist in bucket {BUCKET_NAME}, creating empty structure")
            # File doesn't exist, create empty structure
            existing_data = {
                'interactions': [],
                'value_statements': [],
                'decisions': [],
                'metadata': {
                    'created_at': utcnow().isoformat(),
                    'version': '1.0'
                }
            }
        else:
            print(f"S3 ClientError: {e.response['Error']['Code']} - {type(e).__name__}")
            raise e
    except Exception as e:
        print(f"Unexpected error reading existing data: {type(e).__name__}")
        debug_log(f"Error type: {type(e).__name__}")
        if DEBUG:
            import traceback
            print(f"Full traceback: {traceback.format_exc()}")
        raise e

    return existing_data

def save_data_to_s3(data):
    """Save data to S3"""

    try:
        # Update metadata
        data['metadata']['last_updated'] = utcnow().isoformat()

        debug_log(f"Attempting to save data to S3 bucket: {BUCKET_NAME}, key: {DATA_FILE}")
        debug_log(f"Data size: {len(json.dumps(data))} characters")

        s3.put_object(
            Bucket=BUCKET_NAME,
            Key=DATA_FILE,
            Body=json.dumps(data, indent=2),
            ContentType='application/json'
        )
        debug_log("Successfully saved data to S3")

    except Exception as e:
        print(f"Error saving data to S3: {type(e).__name__}")
        debug_log(f"Error type: {type(e).__name__}")
        if DEBUG:
            import traceback
            print(f"Full traceback: {traceback.format_exc()}")
        raise e

def validate_data(data_type, data):
    """Validate data structure based on type"""
    error = validate_structure(data_type, data)
    if error:
        return error

    # Reject rows that are just the form's defaults: every real entry has
    # at least one tag / a statement / a name.
    if data_type == 'interactions' and not [t for t in data['context_tags'] if str(t).strip()]:
        return 'At least one context tag is required'
    if data_type == 'value_statements':
        if not str(data['statement']).strip():
            return 'Statement cannot be blank'
        if not data['category']:
            return 'At least one category is required'
    if data_type == 'decisions' and not str(data['commitment_name']).strip():
        return 'Commitment name cannot be blank'
    return None


def validate_structure(data_type, data):
    """Required fields, types and ranges per data type"""

    if data_type == 'interactions':
        required_fields = ['interaction_id', 'date', 'context_tags', 'energy_delta', 'alignment_score', 'interference_score']
        return validate_fields(data, required_fields, {
            'energy_delta': {'type': int, 'min': -3, 'max': 3},
            'alignment_score': {'type': int, 'min': 0, 'max': 10},
            'interference_score': {'type': int, 'min': 0, 'max': 10},
            'context_tags': {'type': list}
        })

    elif data_type == 'value_statements':
        required_fields = ['value_id', 'date_created', 'statement', 'category', 'confidence']
        return validate_fields(data, required_fields, {
            'confidence': {'type': int, 'min': 1, 'max': 5},
            'category': {'type': list}  # Flexible category validation - accepts list of strings
        })

    elif data_type == 'decisions':
        required_fields = ['selection_id', 'date_committed', 'commitment_name', 'expected_gain', 'review_date']
        return validate_fields(data, required_fields, {
            'expected_gain': {'type': str, 'options': ['skill', 'relationship', 'optionality', 'energy', 'money', 'other']}
        })

    return None

def validate_fields(data, required_fields, field_validations=None):
    """Validate required fields and their constraints"""

    # Check required fields
    for field in required_fields:
        if field not in data:
            return f'Missing required field: {field}'

    # Check field validations
    if field_validations:
        for field, validation in field_validations.items():
            if field in data and data[field] is not None:
                value = data[field]

                # Type validation
                if 'type' in validation:
                    if not isinstance(value, validation['type']):
                        return f'Field {field} must be of type {validation["type"].__name__}'

                # Range validation
                if 'min' in validation and value < validation['min']:
                    return f'Field {field} must be at least {validation["min"]}'
                if 'max' in validation and value > validation['max']:
                    return f'Field {field} must be at most {validation["max"]}'

                # Options validation
                if 'options' in validation and value not in validation['options']:
                    return f'Field {field} must be one of: {validation["options"]}'

    return None
