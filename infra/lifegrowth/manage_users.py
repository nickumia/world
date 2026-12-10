#!/usr/bin/env python3
"""Invite, list, disable or remove members of the tools (not deployed).

Owners come from Terraform's allowed_emails and need no entry here.

  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py add someone@gmail.com --name Sam --tools nutrition
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py list
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py disable someone@gmail.com
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py enable someone@gmail.com
  AWS_PROFILE=... python3 infra/lifegrowth/manage_users.py remove someone@gmail.com

The person also has to be a test user on the Google OAuth consent screen while
it's in "Testing" mode. Changes reach a warm lambda within ~60 s.
"""
import argparse
import sys
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

TABLE = 'life-tracker-users'
TOOLS = ('nutrition', 'checklist', 'energy', 'tracker')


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
    args = ap.parse_args()
    table = boto3.resource('dynamodb').Table(TABLE)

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


if __name__ == '__main__':
    main()
