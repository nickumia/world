#!/usr/bin/env python3
"""Invite, list, disable or remove members of the tools, and recover a
person's nutrition data from an earlier version (not deployed).

Owners come from Terraform's allowed_emails and need no entry here.

  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py add someone@gmail.com --name Sam --tools nutrition
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py list
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py disable someone@gmail.com
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py enable someone@gmail.com
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py remove someone@gmail.com

Recovery (the bucket keeps every earlier version for 90 days after it's
replaced, e.g. after "Delete all my data"). WHO = a member's email, or the
account ID folder under users/ (`files` shows them; the owner's is the one
with no email):
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py files
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py versions WHO
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py restore WHO VERSION_ID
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
import sys
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

TABLE = 'life-tracker-users'
BUCKET = 'kamutiv-life-tracker-data'
FILE = 'users/{}/nutrition.json'
TOOLS = ('nutrition', 'checklist', 'energy', 'tracker')
REGION = os.environ.get('AWS_REGION') or 'us-east-1'   # where the lambda, table and bucket live


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('add', help='invite someone (or update their name/tools)')
    a.add_argument('email')
    a.add_argument('--name', default='')
    a.add_argument('--tools', default='nutrition', help=f"comma separated: {', '.join(TOOLS)}")
    sub.add_parser('list')
    for c in ('disable', 'enable', 'remove'):
        sub.add_parser(c).add_argument('email')
    sub.add_parser('files', help="list everyone's nutrition files")
    v = sub.add_parser('versions', help="list earlier versions of someone's nutrition file")
    v.add_argument('who')
    v.add_argument('--limit', type=int, default=20)
    rs = sub.add_parser('restore', help='make an earlier version the current one')
    rs.add_argument('who')
    rs.add_argument('version_id')
    args = ap.parse_args()
    table = boto3.resource('dynamodb', region_name=REGION).Table(TABLE)

    if args.cmd in ('files', 'versions', 'restore'):
        return data_command(args, table)

    if args.cmd == 'list':
        for it in sorted(table.scan().get('Items', []), key=lambda i: i['email']):
            state = 'disabled' if it.get('disabled') else ('signed in' if it.get('sub') else 'invited')
            print(f"{it['email']:40} {it.get('name', ''):16} {','.join(it.get('tools', [])):20} {state}")
        return

    email = args.email.strip().lower()
    if args.cmd == 'add':
        tools = [t.strip() for t in args.tools.split(',') if t.strip()]
        bad = [t for t in tools if t not in TOOLS]
        if bad:
            sys.exit(f"unknown tool(s): {', '.join(bad)}")
        table.update_item(
            Key={'email': email},
            UpdateExpression='SET #n = :n, #r = :r, tools = :t, invited_at = if_not_exists(invited_at, :now)',
            ExpressionAttributeNames={'#n': 'name', '#r': 'role'},
            ExpressionAttributeValues={':n': args.name, ':r': 'member', ':t': tools, ':now': datetime.now(timezone.utc).isoformat()},
        )
        print(f"invited {email}: {', '.join(tools)}")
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
    elif args.cmd == 'remove':
        table.delete_item(Key={'email': email})
        print(f"removed {email} (their data, if any, is untouched)")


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

    key = FILE.format(account_id(args.who, table))
    if args.cmd == 'versions':
        versions = []
        for page in s3.get_paginator('list_object_versions').paginate(Bucket=BUCKET, Prefix=key):
            versions += [v for v in page.get('Versions', []) if v['Key'] == key]
        versions.sort(key=lambda v: v['LastModified'], reverse=True)
        print(f"{key}: {len(versions)} versions kept (newest first)")
        for v in versions[:args.limit]:
            doc = json.loads(s3.get_object(Bucket=BUCKET, Key=key, VersionId=v['VersionId'])['Body'].read())
            days = doc.get('days', {})
            span = f"{min(days)}..{max(days)}" if days else '-'
            flag = ' RESET (delete all)' if doc.get('metadata', {}).get('reset_at') else ''
            print(f"{v['VersionId']}  {v['LastModified']:%Y-%m-%d %H:%M}  {'current' if v['IsLatest'] else '       '}  {len(days):>4} days {span}{flag}")
        return

    # restore: copy the chosen version on top; the replaced one stays in the history
    s3.head_object(Bucket=BUCKET, Key=key, VersionId=args.version_id)   # fails if it doesn't exist
    s3.copy_object(Bucket=BUCKET, Key=key, CopySource={'Bucket': BUCKET, 'Key': key, 'VersionId': args.version_id},
                   ContentType='application/json', MetadataDirective='REPLACE')
    print(f"restored {key} to version {args.version_id} (the next page load shows it)")


if __name__ == '__main__':
    main()
