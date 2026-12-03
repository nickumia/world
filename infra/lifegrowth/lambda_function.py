import json
import boto3
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from botocore.exceptions import ClientError

# Initialize S3 client
s3 = boto3.client('s3')
BUCKET_NAME = os.environ.get('S3_BUCKET_NAME')
DATA_FILE = 'life_tracker_data.json'
DEBUG = os.environ.get('DEBUG', 'false').lower() == 'true'

# Google sign-in. Every non-OPTIONS request must carry
#   Authorization: Bearer <Google ID token>
# for one of ALLOWED_EMAILS (comma separated), issued to GOOGLE_CLIENT_ID.
# If either is unset, all requests are refused (fail closed).
GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', '').strip()
ALLOWED_EMAILS = {e.strip().lower() for e in os.environ.get('ALLOWED_EMAILS', '').split(',') if e.strip()}
TOKENINFO_URL = 'https://oauth2.googleapis.com/tokeninfo'
GOOGLE_ISSUERS = ('accounts.google.com', 'https://accounts.google.com')
_verified_tokens = {}  # token -> (email, exp); lives as long as the warm container


def verify_google_token(token):
    """Return (email, exp) for a valid Google ID token, or None.

    Google's tokeninfo endpoint checks the signature and expiry; we check
    the audience, issuer and verified email. Fine for a single-user tool.
    """
    url = TOKENINFO_URL + '?' + urllib.parse.urlencode({'id_token': token})
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            info = json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError:
        return None  # 400 = invalid or expired token
    if info.get('aud') != GOOGLE_CLIENT_ID or info.get('iss') not in GOOGLE_ISSUERS:
        return None
    if str(info.get('email_verified')).lower() != 'true':
        return None
    exp = int(info.get('exp', 0))
    if exp <= time.time():
        return None
    return info.get('email', '').lower(), exp


def authenticate(event):
    """Return None if the request is allowed, else (status_code, message)."""
    if not GOOGLE_CLIENT_ID or not ALLOWED_EMAILS:
        print('Auth not configured: set GOOGLE_CLIENT_ID and ALLOWED_EMAILS')
        return 500, 'Sign-in is not configured'

    headers = {k.lower(): v for k, v in (event.get('headers') or {}).items()}
    auth = headers.get('authorization', '')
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
            print(f"Token verification failed: {type(e).__name__}")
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

    try:
        # Standard CORS headers for all responses
        headers = {
            'Access-Control-Allow-Origin': '*',
            'Access-Control-Allow-Headers': 'Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent',
            'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
            'Content-Type': 'application/json'
        }

        if event['httpMethod'] == 'OPTIONS':
            return {'statusCode': 200, 'headers': headers, 'body': ''}

        denied = authenticate(event)
        if denied:
            status, message = denied
            return {'statusCode': status, 'headers': headers, 'body': json.dumps({'error': message})}

        # /nutrition is a separate tool sharing this lambda and its sign-in
        if (event.get('resource') or event.get('path') or '').rstrip('/').endswith('/nutrition'):
            return handle_nutrition(event, headers)

        # Handle POST requests
        if event['httpMethod'] == 'POST':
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
            normalized_data['created_at'] = datetime.utcnow().isoformat()

            # Save to S3
            try:
                debug_log(f"Attempting to save data for type: {data_type}")
                debug_log(f"BUCKET_NAME environment variable: {BUCKET_NAME}")
                existing_data = get_existing_data()
                if data_type not in existing_data:
                    existing_data[data_type] = []
                existing_data[data_type].append(normalized_data)
                save_data_to_s3(existing_data)
                debug_log(f"Successfully saved data to S3")

                return {
                    'statusCode': 200,
                    'headers': headers,
                    'body': json.dumps({
                        'message': 'Data saved successfully',
                        'id': data.get(f'{data_type[:-1]}_id') or data.get('selection_id') or data.get('value_id')
                    })
                }

            except Exception as e:
                print(f"Error saving data: {str(e)}")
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
        print(f"Error: {str(e)}")
        return {
            'statusCode': 500,
            'headers': {
                'Access-Control-Allow-Origin': '*',
                'Content-Type': 'application/json'
            },
            'body': json.dumps({'error': 'Internal server error'})
        }

# ---------------------------------------------------------------------------
# Nutrition checklist (/nutrition)
#
# One JSON document in the same private bucket:
#   items      what can be checked off: foods (with nutrients per serving) and
#              habits, each with a meal slot, default servings and a "why" note
#   targets    per-nutrient {min, max, notes}
#   reference  free-form notes (formulas, schedules, reasoning)
#   days       {"YYYY-MM-DD": {"entries": {item_id: {servings, per, name, unit}},
#                              "note": "..."}}
# Log entries snapshot the item's nutrients so editing an item later doesn't
# rewrite history. The repo only holds this code; the content lives in S3.
# ---------------------------------------------------------------------------
import re
import secrets

NUTRITION_FILE = 'nutrition_data.json'
NUTRIENTS = ('protein_g', 'calcium_mg', 'sodium_mg', 'potassium_mg', 'oxalate_mg', 'omega3_mg', 'fluid_oz')
SLOTS = ('morning', 'midday', 'afternoon', 'evening', 'anytime')
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
ID_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,63}$')


def empty_nutrition_doc():
    return {'version': 1, 'items': [], 'targets': {}, 'reference': '', 'days': {}, 'metadata': {}}


def get_nutrition_doc():
    try:
        response = s3.get_object(Bucket=BUCKET_NAME, Key=NUTRITION_FILE)
        doc = json.loads(response['Body'].read().decode('utf-8'))
    except ClientError as e:
        if e.response['Error']['Code'] != 'NoSuchKey':
            raise
        doc = empty_nutrition_doc()
    for k, v in empty_nutrition_doc().items():
        doc.setdefault(k, v)
    return doc


def save_nutrition_doc(doc):
    doc['metadata']['last_updated'] = datetime.utcnow().isoformat()
    s3.put_object(Bucket=BUCKET_NAME, Key=NUTRITION_FILE,
                  Body=json.dumps(doc, indent=2), ContentType='application/json')


def _num(value, name, lo=0, hi=100000):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{name} must be a number')
    if not lo <= value <= hi:
        raise ValueError(f'{name} must be between {lo} and {hi}')
    return value


def _text(value, name, max_len, required=False):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise ValueError(f'{name} must be text')
    value = value.strip()
    if required and not value:
        raise ValueError(f'{name} cannot be blank')
    if len(value) > max_len:
        raise ValueError(f'{name} is too long (max {max_len})')
    return value


def clean_nutrients(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError('nutrients must be an object')
    out = {}
    for key, value in raw.items():
        if key not in NUTRIENTS:
            raise ValueError(f'Unknown nutrient: {key}')
        if value is None or value == '':
            continue
        out[key] = _num(value, key)
    return out


def clean_item(raw, existing_ids):
    if not isinstance(raw, dict):
        raise ValueError('item must be an object')
    name = _text(raw.get('name'), 'name', 80, required=True)
    item_id = raw.get('id')
    if item_id:
        if not isinstance(item_id, str) or not ID_RE.match(item_id):
            raise ValueError('Invalid item id')
    else:
        base = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:40] or 'item'
        item_id = f'{base}-{secrets.token_hex(3)}'
    kind = raw.get('kind', 'food')
    if kind not in ('food', 'habit'):
        raise ValueError('kind must be food or habit')
    slot = raw.get('slot', 'anytime')
    if slot not in SLOTS:
        raise ValueError(f'slot must be one of {SLOTS}')
    return {
        'id': item_id,
        'name': name,
        'kind': kind,
        'slot': slot,
        'unit': _text(raw.get('unit'), 'unit', 30),
        'default_servings': _num(raw.get('default_servings', 1), 'default_servings', 0, 50),
        'nutrients': clean_nutrients(raw.get('nutrients')) if kind == 'food' else {},
        'notes': _text(raw.get('notes'), 'notes', 4000),
        'order': int(_num(raw.get('order', 0), 'order', -1000, 1000)),
        'archived': bool(raw.get('archived', False)),
    }


def clean_targets(raw):
    if not isinstance(raw, dict):
        raise ValueError('targets must be an object')
    out = {}
    for key, t in raw.items():
        if key not in NUTRIENTS:
            raise ValueError(f'Unknown nutrient: {key}')
        if not isinstance(t, dict):
            raise ValueError(f'target {key} must be an object')
        entry = {}
        for bound in ('min', 'max'):
            if t.get(bound) not in (None, ''):
                entry[bound] = _num(t[bound], f'{key} {bound}')
        if 'min' in entry and 'max' in entry and entry['min'] > entry['max']:
            raise ValueError(f'{key}: min is above max')
        entry['notes'] = _text(t.get('notes'), f'{key} notes', 2000)
        out[key] = entry
    return out


def _date(value):
    if not isinstance(value, str) or not DATE_RE.match(value):
        raise ValueError('date must be YYYY-MM-DD')
    try:
        datetime.strptime(value, '%Y-%m-%d')
    except ValueError:
        raise ValueError('date is not a real calendar date')
    return value


def apply_nutrition_action(doc, body):
    """Mutate doc according to one POSTed action. Raises ValueError on bad input."""
    action = body.get('action')
    items = {i['id']: i for i in doc['items']}

    if action == 'log':
        date = _date(body.get('date'))
        item = items.get(body.get('item_id'))
        if not item:
            raise ValueError('Unknown item')
        servings = _num(body.get('servings'), 'servings', 0, 50)
        day = doc['days'].setdefault(date, {'entries': {}, 'note': ''})
        if servings == 0:
            day['entries'].pop(item['id'], None)
        else:
            day['entries'][item['id']] = {
                'servings': servings,
                'per': dict(item['nutrients']),
                'name': item['name'],
                'unit': item['unit'],
                'logged_at': datetime.utcnow().isoformat(),
            }
        if not day['entries'] and not day.get('note'):
            del doc['days'][date]

    elif action == 'note':
        date = _date(body.get('date'))
        note = _text(body.get('note'), 'note', 4000)
        day = doc['days'].setdefault(date, {'entries': {}, 'note': ''})
        day['note'] = note
        if not day['entries'] and not note:
            del doc['days'][date]

    elif action == 'save_item':
        item = clean_item(body.get('item'), items)
        if item['id'] in items:
            doc['items'] = [item if i['id'] == item['id'] else i for i in doc['items']]
        else:
            doc['items'].append(item)

    elif action == 'save_targets':
        doc['targets'] = clean_targets(body.get('targets'))

    elif action == 'save_reference':
        doc['reference'] = _text(body.get('reference'), 'reference', 50000)

    else:
        raise ValueError('Unknown action')


def handle_nutrition(event, headers):
    method = event['httpMethod']
    try:
        if method == 'GET':
            return {'statusCode': 200, 'headers': headers, 'body': json.dumps(get_nutrition_doc())}
        if method != 'POST':
            return {'statusCode': 405, 'headers': headers, 'body': json.dumps({'error': 'Method not allowed'})}
        try:
            body = json.loads(event.get('body') or '{}')
        except json.JSONDecodeError:
            body = None
        if not isinstance(body, dict):
            return {'statusCode': 400, 'headers': headers, 'body': json.dumps({'error': 'Body must be a JSON object'})}
        doc = get_nutrition_doc()
        try:
            apply_nutrition_action(doc, body)
        except ValueError as e:
            return {'statusCode': 400, 'headers': headers, 'body': json.dumps({'error': str(e)})}
        save_nutrition_doc(doc)
        return {'statusCode': 200, 'headers': headers, 'body': json.dumps(doc)}
    except Exception as e:
        print(f"Nutrition error: {type(e).__name__}: {e}")
        return {'statusCode': 500, 'headers': headers, 'body': json.dumps({'error': 'Internal server error'})}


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
    data['created_at'] = datetime.utcnow().isoformat()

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
        print(f"Error saving data: {str(e)}")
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
        print(f"Error retrieving data: {str(e)}")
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
        debug_log(f"Successfully retrieved existing data from S3")
    except ClientError as e:
        if e.response['Error']['Code'] == 'NoSuchKey':
            debug_log(f"File {DATA_FILE} doesn't exist in bucket {BUCKET_NAME}, creating empty structure")
            # File doesn't exist, create empty structure
            existing_data = {
                'interactions': [],
                'value_statements': [],
                'decisions': [],
                'metadata': {
                    'created_at': datetime.utcnow().isoformat(),
                    'version': '1.0'
                }
            }
        else:
            print(f"S3 ClientError: {e.response['Error']['Code']} - {str(e)}")
            raise e
    except Exception as e:
        print(f"Unexpected error reading existing data: {str(e)}")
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
        data['metadata']['last_updated'] = datetime.utcnow().isoformat()

        debug_log(f"Attempting to save data to S3 bucket: {BUCKET_NAME}, key: {DATA_FILE}")
        debug_log(f"Data size: {len(json.dumps(data))} characters")

        s3.put_object(
            Bucket=BUCKET_NAME,
            Key=DATA_FILE,
            Body=json.dumps(data, indent=2),
            ContentType='application/json'
        )
        debug_log(f"Successfully saved data to S3")

    except Exception as e:
        print(f"Error saving data to S3: {str(e)}")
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
