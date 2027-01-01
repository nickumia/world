#!/usr/bin/env python3
"""Invite, list, disable, sign out or remove members of the tools, and
recover a person's data from an earlier version (not deployed).

Owners come from Terraform's allowed_emails and need no entry here.

  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py add someone@gmail.com --name Sam --tools nutrition
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py list
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py disable someone@gmail.com
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py enable someone@gmail.com
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py signout someone@gmail.com
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py remove someone@gmail.com
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py purge someone@gmail.com

`add` gives the tools for free and emails them a welcome for any that are
new to them (--no-email skips it). Running it again sends nothing twice.

`signout` ends every session they have open: tokens issued before now are
refused, so each page has to sign in again (a lost phone: also have them
sign out of Google on it, or it can sign straight back in). `remove` drops
only the invite and leaves their data; `purge` removes the person in one
step: invite, files, checklist inbox, what they shared into others'
inboxes (#189), and the talks they host with their sign-up lists (#229). Its backup is the bucket's history, as the privacy page
says: earlier versions are kept 90 days, then gone, so nothing is copied
off AWS; it prints what `restore` needs within that window.

Recovery (the bucket keeps every earlier version for 90 days after it's
replaced, e.g. after "Delete all my data"). WHO = a member's email, or the
account ID folder under users/ (`files` shows them; the owner's is the one
with no email):
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py files
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py versions WHO
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py restore WHO VERSION_ID
Both take --file checklist (or fitness) for that tool's file instead of nutrition's.
`restore` copies that version back as the current file; the version it
replaces stays in the history, so a restore can be undone the same way.

The Google OAuth consent screen is published, so any Google account gets
through Google's sign-in; this invite list is what lets someone in. Changes
reach a warm lambda within ~60 s. Everything is in us-east-1 (set AWS_REGION
to override); a profile's own default region is ignored.
"""
import argparse
import json
import os
import hashlib
import sys
import time
from datetime import datetime, timezone

import boto3
from botocore.exceptions import BotoCoreError, ClientError

TABLE = 'life-tracker-users'
BUCKET = 'kamutiv-life-tracker-data'
FILES = {'nutrition': 'users/{}/nutrition.json', 'checklist': 'users/{}/checklist.json',
         'fitness': 'users/{}/fitness.json'}
INBOX = 'shared/{}/checklist.json'   # what others share with an email (the lambda's inbox_key)
LAMBDA_MEMBER_CACHE_S = 60          # a warm lambda may act on an old invite this long
TOOLS = ('nutrition', 'checklist', 'fitness', 'energy', 'tracker', 'talks')   # talks: hosting talks (infra/email-query, #229)
TALKS_TABLE, SIGNUPS_TABLE, LOGOS_TABLE = 'email-query-talks', 'email-query-signups', 'setsuna-talk-logos'
TOOL_NAMES = {'talks': 'Passaround', 'checklist': 'Orbit', 'nutrition': 'Hearty', 'energy': 'Ki',
              'tracker': 'Life tracker'}   # where the name isn't just the id
SITE_URL = 'https://setsunaya.com'
MAIL_FROM, REPLY_TO = 'Setsuna <invites@setsunaya.com>', 'hello@setsunaya.com'   # as infra/billing
REGION = os.environ.get('AWS_REGION') or 'us-east-1'   # where the lambda, table and bucket live


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('add', help='invite someone (or update their name/tools)')
    a.add_argument('email')
    a.add_argument('--name', default='')
    a.add_argument('--no-email', action='store_true', help="don't send the welcome email")
    a.add_argument('--tools', required=True, help=f"comma separated: {', '.join(TOOLS)}")
    sub.add_parser('list')
    for c in ('disable', 'enable', 'signout', 'remove'):
        sub.add_parser(c).add_argument('email')
    pg = sub.add_parser('purge', help='remove someone and all their data in one step')
    pg.add_argument('email')
    pg.add_argument('--yes', action='store_true', help="don't ask to confirm")
    sub.add_parser('files', help="list everyone's nutrition files")
    v = sub.add_parser('versions', help="list earlier versions of someone's nutrition file")
    v.add_argument('who')
    v.add_argument('--limit', type=int, default=20)
    rs = sub.add_parser('restore', help='make an earlier version the current one')
    rs.add_argument('who')
    rs.add_argument('version_id')
    for c in (v, rs):
        c.add_argument('--file', choices=sorted(FILES), default='nutrition')
    args = ap.parse_args()
    table = boto3.resource('dynamodb', region_name=REGION).Table(TABLE)

    if args.cmd in ('files', 'versions', 'restore'):
        return data_command(args, table)

    if args.cmd == 'list':
        for it in sorted(table.scan().get('Items', []), key=lambda i: i['email']):
            if 'role' not in it and 'tools' not in it:
                continue   # not an invite: a tool's call count, or an owner's last use
            state = 'disabled' if it.get('disabled') else ('signed in' if it.get('sub') else 'invited')
            billed = it.get('billed') or set()   # tools opened by payment (infra/billing), shown with a $
            tools = ','.join(t + ('$' if t in billed else '') for t in it.get('tools', []))
            print(f"{it['email']:40} {it.get('name', ''):16} {tools:20} {state}")
        return

    email = args.email.strip().lower()
    if args.cmd == 'purge':
        return purge(email, table, boto3.client('s3', region_name=REGION), args.yes,
                     talks=boto3.client('dynamodb', region_name=REGION))
    if args.cmd == 'add':
        tools = [t.strip() for t in args.tools.split(',') if t.strip()]
        bad = [t for t in tools if t not in TOOLS]
        if bad:
            sys.exit(f"unknown tool(s): {', '.join(bad)}")
        if not tools:
            sys.exit('name at least one tool')
        before = table.get_item(Key={'email': email}, ConsistentRead=True).get('Item') or {}
        add_member(table, email, args.name, tools)
        new = [t for t in dict.fromkeys(tools) if t not in (before.get('tools') or [])]
        if new and not args.no_email and not before.get('disabled'):
            send_welcome(boto3.client('sesv2', region_name=REGION), email, new, first=not before.get('tools'))
    elif args.cmd in ('disable', 'enable'):
        try:
            table.update_item(Key={'email': email}, UpdateExpression='SET disabled = :d',
                              ConditionExpression='attribute_exists(email)',
                              ExpressionAttributeValues={':d': args.cmd == 'disable'})
        except ClientError as e:
            if e.response['Error']['Code'] == 'ConditionalCheckFailedException':
                sys.exit(f"{email} is not invited")
            raise
        print(f"{args.cmd}d {email}")
    elif args.cmd == 'signout':
        if not set_member(table, email, tokens_after=int(time.time())):
            sys.exit(f"{email} is not invited (owners can't be signed out this way)")
        print(f"signed out {email} everywhere (within ~{LAMBDA_MEMBER_CACHE_S} s); they can sign in again")
    elif args.cmd == 'remove':
        table.delete_item(Key={'email': email})
        print(f"removed {email} (their data, if any, is untouched; `purge` removes both)")


def add_member(table, email, name, tools):
    """Invite someone (or change their tools) for free. Tools they pay for
    (infra/billing marks them in `billed`) stay on: free access given here is
    added next to them, never in place of them."""
    paid = sorted((table.get_item(Key={'email': email}).get('Item') or {}).get('billed') or set())
    kept = [t for t in paid if t not in tools]
    if kept:
        print(f"keeping paid tool(s): {', '.join(kept)}")
    tools = list(tools) + kept
    table.update_item(
        Key={'email': email},
        UpdateExpression='SET #n = :n, #r = :r, tools = :t, invited_at = if_not_exists(invited_at, :now)',
        ExpressionAttributeNames={'#n': 'name', '#r': 'role'},
        ExpressionAttributeValues={':n': name, ':r': 'member', ':t': tools, ':now': datetime.now(timezone.utc).isoformat()},
    )
    print(f"invited {email}: {', '.join(tools)}")
    return tools


def welcome_text(email, tools, first=True):
    """(subject, text) for someone given tools for free. The paid one is
    email_welcome in infra/billing/billing.py; keep their voice the same."""
    named = [(TOOL_NAMES.get(t, t.capitalize()), f'{SITE_URL}/{t}') for t in tools]
    one = len(named) == 1
    names = named[0][0] if one else ', '.join(n for n, _ in named[:-1]) + ' and ' + named[-1][0]
    are, links = 'is' if one else 'are', named[0][1] if one else '\n'.join(f'{n}: {u}' for n, u in named)
    hello = "I'm so happy you're here! " if first else ''
    return f'{names} {are} open', (
        "Hi!\n\n"
        f"{hello}{names} {are} open for you now:\n{links}\n\n"
        f"{'It' if one else 'They'}'{'s' if one else 're'} on me, so there's nothing to pay. "
        f"Just sign in with the Google account for {email}.\n\n"
        "I'm always happy to hear from you! Tell me what you like, what's confusing or what you wish it did, or "
        "just say hi and tell me a little about yourself. Reply any time, it comes straight to me.\n\n"
        "From the desk of Setsuna\n")


def send_welcome(ses, email, tools, first=True):
    """Email the welcome. They have access either way, so a failure only
    prints the text to send by hand."""
    subject, text = welcome_text(email, tools, first)
    try:
        ses.send_email(FromEmailAddress=MAIL_FROM, Destination={'ToAddresses': [email]}, ReplyToAddresses=[REPLY_TO],
                       Content={'Simple': {'Subject': {'Data': subject, 'Charset': 'UTF-8'},
                                           'Body': {'Text': {'Data': text, 'Charset': 'UTF-8'}}}})
    except (BotoCoreError, ClientError) as e:
        print(f"They have access, but the welcome email wasn't sent ({e}). To send it yourself:\n\n{subject}\n\n{text}")
        return False
    print(f"emailed {email}: {subject}")
    return True


def set_member(table, email, **values):
    """Set attributes on an existing invite. False if there's no invite."""
    names = {f'#a{i}': k for i, k in enumerate(values)}
    try:
        table.update_item(Key={'email': email}, ConditionExpression='attribute_exists(email)',
                          UpdateExpression='SET ' + ', '.join(f'{n} = :v{i}' for i, n in enumerate(names)),
                          ExpressionAttributeNames=names,
                          ExpressionAttributeValues={f':v{i}': v for i, v in enumerate(values.values())})
    except ClientError as e:
        if e.response['Error']['Code'] == 'ConditionalCheckFailedException':
            return False
        raise
    return True


def inbox_key(email):
    return INBOX.format(hashlib.sha256(email.strip().lower().encode()).hexdigest()[:32])


def _current_versions(s3, prefix):
    """{key: version_id} of the current objects under a prefix."""
    out = {}
    for page in s3.get_paginator('list_object_versions').paginate(Bucket=BUCKET, Prefix=prefix):
        out.update({v['Key']: v['VersionId'] for v in page.get('Versions', []) if v['IsLatest']})
    return out


def _inboxes_with(s3, sub):
    """Other people's inboxes holding items this account shared, as keys."""
    found = []
    for page in s3.get_paginator('list_objects_v2').paginate(Bucket=BUCKET, Prefix='shared/'):
        for obj in page.get('Contents', []):
            doc = json.loads(s3.get_object(Bucket=BUCKET, Key=obj['Key'])['Body'].read())
            if sub in (doc.get('from') or {}):
                found.append(obj['Key'])
    return found


def _drop_from_inbox(s3, key, sub):
    """Remove one sender from an inbox without losing a save the lambda makes meanwhile."""
    for _ in range(5):
        resp = s3.get_object(Bucket=BUCKET, Key=key)
        doc = json.loads(resp['Body'].read())
        if sub not in (doc.get('from') or {}):
            return
        del doc['from'][sub]
        try:
            s3.put_object(Bucket=BUCKET, Key=key, Body=json.dumps(doc, indent=2), ContentType='application/json', IfMatch=resp['ETag'])
            return
        except ClientError as e:
            if e.response.get('ResponseMetadata', {}).get('HTTPStatusCode') not in (409, 412):
                raise
    sys.exit(f"{key} kept changing; run purge again")


def hosted_talks(db, sub):
    """Slugs of the talks this account hosts."""
    slugs, kwargs = [], {'TableName': TALKS_TABLE, 'FilterExpression': 'host = :h',
                         'ExpressionAttributeValues': {':h': {'S': sub}}}
    while True:
        res = db.scan(**kwargs)
        slugs += [i['slug']['S'] for i in res.get('Items', [])]
        if 'LastEvaluatedKey' not in res:
            return slugs
        kwargs['ExclusiveStartKey'] = res['LastEvaluatedKey']


def delete_talk(db, slug):
    """Close a talk, delete its sign-ups, then the talk (as the talks lambda does)."""
    try:
        db.update_item(TableName=TALKS_TABLE, Key={'slug': {'S': slug}}, UpdateExpression='SET #o = :f',
                       ConditionExpression='attribute_exists(slug)', ExpressionAttributeNames={'#o': 'open'},
                       ExpressionAttributeValues={':f': {'BOOL': False}})
    except ClientError as e:
        if e.response['Error']['Code'] != 'ConditionalCheckFailedException':
            raise
        return
    kwargs = {'TableName': SIGNUPS_TABLE, 'KeyConditionExpression': 'talk = :t',
              'ExpressionAttributeValues': {':t': {'S': slug}}, 'ProjectionExpression': 'talk, email'}
    while True:
        res = db.query(**kwargs)
        keys = [{'talk': i['talk'], 'email': i['email']} for i in res.get('Items', [])]
        for n in range(0, len(keys), 25):
            requests = [{'DeleteRequest': {'Key': k}} for k in keys[n:n + 25]]
            while requests:
                left = db.batch_write_item(RequestItems={SIGNUPS_TABLE: requests})
                requests = left.get('UnprocessedItems', {}).get(SIGNUPS_TABLE, [])
                if requests:
                    time.sleep(0.5)
        if 'LastEvaluatedKey' not in res:
            break
        kwargs['ExclusiveStartKey'] = res['LastEvaluatedKey']
    db.delete_item(TableName=LOGOS_TABLE, Key={'slug': {'S': slug}})
    db.delete_item(TableName=TALKS_TABLE, Key={'slug': {'S': slug}})


def purge(email, table, s3, yes=False, wait=time.sleep, talks=None):
    """Invite + data in one step. Safe to run again if it stops partway:
    the invite goes last, so the next run still knows their account ID."""
    item = table.get_item(Key={'email': email}, ConsistentRead=True).get('Item')
    if not item:
        sys.exit(f"{email} is not invited (owners are removed in Terraform; their data stays)")
    sub = item.get('sub')
    files = _current_versions(s3, f'users/{sub}/') if sub else {}
    files.update(_current_versions(s3, inbox_key(email)))
    others = [k for k in _inboxes_with(s3, sub) if k != inbox_key(email)] if sub else []
    their_talks = hosted_talks(talks, sub) if sub and talks is not None else []

    print(f"purge {email} (account {sub or 'never signed in'}):")
    for key in files:
        print(f"  delete {key}")
    print(f"  remove what they shared from {len(others)} other inbox(es)")
    for slug in their_talks:
        print(f"  delete talk {slug} and its sign-up list (no undo past the tables' 35-day backups)")
    print("  delete the invite")
    if not yes and input(f"Type {email} to go ahead: ").strip().lower() != email:
        sys.exit("stopped, nothing changed")

    # 1. Lock them out first, so nothing they do lands after the deletes.
    set_member(table, email, disabled=True, tokens_after=int(time.time()))
    if not item.get('disabled'):
        print(f"disabled; waiting {LAMBDA_MEMBER_CACHE_S + 5} s for warm lambdas to see it...")
        wait(LAMBDA_MEMBER_CACHE_S + 5)
    # 2. Their items in others' inboxes, then their own files and inbox.
    for key in others:
        _drop_from_inbox(s3, key, sub)
    for key in files:
        s3.delete_object(Bucket=BUCKET, Key=key)
    for slug in their_talks:
        delete_talk(talks, slug)
    # 3. The invite.
    table.delete_item(Key={'email': email})

    print(f"purged {email}.")
    if files:
        print("Earlier versions stay in the bucket for 90 days, then are gone. To undo within that time:")
        for key, version in files.items():
            name = key.rsplit('/', 1)[-1].split('.')[0]
            if key.startswith('users/'):
                print(f"  manage_users.py restore {sub} {version} --file {name}")
            else:
                print(f"  (their inbox {key}, version {version}: rebuilt as others save)")
        print("and invite them again with `add` (they keep the same account folder).")


def account_id(who, table):
    if '@' not in who:
        return who
    item = table.get_item(Key={'email': who.strip().lower()}).get('Item')
    if not item or not item.get('sub'):
        sys.exit(f"{who} has no account ID yet (not invited, or never signed in). Owners: use the folder from `files`.")
    return item['sub']


def data_command(args, table):
    s3 = boto3.client('s3', region_name=REGION)
    if args.cmd == 'files':
        by_sub = {it['sub']: it['email'] for it in table.scan().get('Items', []) if it.get('sub')}
        for page in s3.get_paginator('list_objects_v2').paginate(Bucket=BUCKET, Prefix='users/'):
            for obj in page.get('Contents', []):
                sub = obj['Key'].split('/')[1]
                print(f"{sub:24} {by_sub.get(sub, '(owner / no invite)'):32} {obj['LastModified']:%Y-%m-%d %H:%M} {obj['Size']:>8} B")
        return

    key = FILES[getattr(args, 'file', 'nutrition')].format(account_id(args.who, table))
    if args.cmd == 'versions':
        versions = []
        for page in s3.get_paginator('list_object_versions').paginate(Bucket=BUCKET, Prefix=key):
            versions += [v for v in page.get('Versions', []) if v['Key'] == key]
        versions.sort(key=lambda v: v['LastModified'], reverse=True)
        print(f"{key}: {len(versions)} versions kept (newest first)")
        for v in versions[:args.limit]:
            doc = json.loads(s3.get_object(Bucket=BUCKET, Key=key, VersionId=v['VersionId'])['Body'].read())
            if 'days' in doc:
                days = doc['days']
                summary = f"{len(days):>4} days {f'{min(days)}..{max(days)}' if days else '-'}"
            else:
                summary = f"{len(doc.get('items') or []):>4} items"
            flag = ' RESET (delete all)' if doc.get('metadata', {}).get('reset_at') else ''
            print(f"{v['VersionId']}  {v['LastModified']:%Y-%m-%d %H:%M}  {'current' if v['IsLatest'] else '       '}  {summary}{flag}")
        return

    # restore: copy the chosen version on top; the replaced one stays in the history
    s3.head_object(Bucket=BUCKET, Key=key, VersionId=args.version_id)   # fails if it doesn't exist
    s3.copy_object(Bucket=BUCKET, Key=key, CopySource={'Bucket': BUCKET, 'Key': key, 'VersionId': args.version_id},
                   ContentType='application/json', MetadataDirective='REPLACE')
    print(f"restored {key} to version {args.version_id} (the next page load shows it)")


if __name__ == '__main__':
    main()
