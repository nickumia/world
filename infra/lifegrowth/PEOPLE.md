# Adding a person to the tools

How to let someone else use the private tools (nutrition, checklist), and
how sharing checklist items with them works. Run the commands from the repo
root with AWS credentials for the account (`AWS_PROFILE=...`, a profile that
can write the `life-tracker-users` table) and `boto3` installed
(`python3 -m pip install --user boto3 "botocore[crt]"`; the crt extra is what
`aws login` credentials need). The script uses us-east-1 by itself.

## Who can use what

- **Owners** (Terraform's `allowed_emails`) can use every tool.
- **Members** are invited one by one, and each invite lists the tools that
  person may use. Only tools that keep each person's data separate can be
  opened by members: `nutrition`, `checklist` and `fitness`. Energy and the archived
  tracker stay owner-only.
- Everyone's data is private to them. Their files are under
  `users/<account id>/` in the bucket. Nobody else sees them unless an
  item is shared (below).

## Adding someone

1. **Invite them.** The tools are comma separated:

   ```sh
   python3 infra/lifegrowth/manage_users.py add them@gmail.com --name Sam --tools nutrition,checklist
   ```

   This is free access, and it emails them a welcome with links to the tools
   that are new to them. Add `--no-email` to skip that. If the email can't be
   sent, they still have access and the text is printed for you to send.

   Running `add` again for the same email updates their name or tools.
   Add `talks` to let them host their own talks at `/talks` (they see only
   their own sign-up lists; see `infra/email-query/README.md`).

2. **That's it on Google's side.** The OAuth consent screen is published
   (not in *Testing* mode), so any Google account can get through Google's
   sign-in. The invite list above is what decides who gets in: anyone not
   on it is told their account isn't allowed.

3. **They sign in** on `/nutrition` or `/checklist`. The first sign-in ties
   the invite to their Google account. After that, a different account using
   the same email is refused.

4. **Check it worked:** `manage_users.py list` shows them as "signed in".

## Sharing checklist items with them

Once they can use the checklist, you can share with them by typing their
email under **Share with** in the item editor (the one they sign in with).
Nobody sees a list of who else uses the checklist. If the email doesn't
use it, the item saves without sharing and the page says so. People
you've shared with before show up under "Shared with before" for one tap
next time (× removes one from those suggestions).

- Ticking a person shares the item **view-only**. They see its name and
  status, e.g. "last done Dec 9 · every 10 days", under **Shared with you**.
  They can't change it, or check it off unless you allow that (next).
- Ticking **check it off** lets them check it off for both of you, one-offs
  included, and undo their own check-off. You see "by Mom" on it. Off by
  default; editing, archiving, OBE and deleting stay yours.
- To share a **whole space**, use **Share with** when editing the space. It
  covers everything in it, including items added later. Moving an item out,
  or archiving the space, stops sharing it.
- Ticking **notes** or **check-off history** as well sends those too. Both
  are off by default.
- Their copy updates whenever you save anything, so it follows edits,
  check-offs, OBE and un-sharing. Archived items drop out of their view. A
  finished or OBE one-off stays visible for 7 days so they see it closed.
- To stop sharing, untick them and save.

They can share their own items with you the same way.

## Changing or removing someone

| Command | What it does |
|---|---|
| `manage_users.py list` | Everyone invited, their tools, and whether they've signed in |
| `manage_users.py add EMAIL --tools ...` | Invite for free and email a welcome, or change their name or tools |
| `manage_users.py disable EMAIL` | Block sign-in; keeps the invite and their data |
| `manage_users.py enable EMAIL` | Undo `disable` |
| `manage_users.py signout EMAIL` | End every open session; they can sign in again |
| `manage_users.py remove EMAIL` | Delete the invite; their data stays in the bucket |
| `manage_users.py purge EMAIL` | Remove them completely: invite, files, inbox, what they shared (restorable 90 days), and talks they host with their sign-ups |
| `manage_users.py files` | List everyone's nutrition files |
| `manage_users.py versions` / `restore` | Recover an earlier version of someone's nutrition file, or checklist with `--file checklist` (see README_TRACKER.md) |

## Trying it locally first

`npm run dev:local` signs you in as the owner. To see the page as someone
else, list them in `.dev-data/members.json` (gitignored, local only):

```json
[{"email": "sam@local", "name": "Sam", "tools": ["nutrition", "checklist"]}]
```

Then run `npm run dev:local -- --as sam@local`. To test sharing, share an
item from your side, then restart as them.
