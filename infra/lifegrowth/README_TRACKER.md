# Life Tracker MVP

A simple web-based data entry system for tracking interactions, value statements, and selections with AWS Lambda backend and S3 storage.

> **Location note:** this lived at `terraform/aws/lifegrowth/` until the site
> rebuild. The `aws` in that path was there to leave room for other providers,
> e.g. a Google Cloud Functions version. The directory is now provider-neutral
> (`infra/lifegrowth/`), and everything here is currently AWS only. If a second
> provider is ever added, give each its own subdirectory, e.g. `aws/` and
> `gcp/`.

## Deploying (CI)

Changes here deploy themselves: `.github/workflows/infra.yml` runs Terraform
in GitHub Actions with a short-lived AWS role; the state is
`lifegrowth.tfstate` in the S3 state bucket and the variables are the
`TFVARS_LIFEGROWTH` secret (see `infra/README.md`). A pull request touching
`infra/lifegrowth/` gets a read-only plan in its checks; merging to `main`
applies it. It can also be run by hand from the Actions tab (on `main`).
For a code-only fix when CI can't run: `scripts/deploy-lambda.sh lifegrowth`.

## Archived (December 2026)

The life tracker itself (`/tracker`, `/analytics`) is retired and no longer
listed on `/tools`. Its data and pages stay: reads work as before, behind
sign-in. New entries are refused unless the Terraform variable
`tracker_accepts_entries` is set to `true`, which needs no code change. The
lambda keeps running either way because `/nutrition`, `/checklist`,
`/energy` and `/reach` share it.

## Sign-in

Only allow-listed Google accounts can use the API. The pages (`/tracker`,
`/analytics`) show a "Sign in with Google" bar and send the Google ID token as
`Authorization: Bearer <token>`. The lambda checks it itself with PyJWT
against Google's published signing keys (fetched from
`https://www.googleapis.com/oauth2/v3/certs`, kept an hour, refetched when
Google rotates to a key it hasn't seen): RS256 signature, audience =
`google_client_id`, Google as issuer, not expired, email verified. No call to
Google per token, so many users or a Google rate limit don't matter (#189).
If Google's keys can't be fetched the answer is 503 ("try again"), never a
pass. Then it decides who the person is and what they may use (see *Who can
use what* below). If the client ID or the owner list is unset, every request
is refused.

Once a Google sign-in is accepted, the answer also carries a 30-day session
of the site's own, so other tabs and later visits don't ask Google again
(*Sessions and removing someone* below).

**Packages:** PyJWT + cryptography come from a Lambda layer
(`setsuna-tools-deps`), pinned in `requirements.txt`. CI runs
`build_layer.sh` before each plan (it calls `infra/build_layer.sh`: Linux x86_64 wheels for python3.15 into
`build/layer/`, gitignored), and Terraform zips that into the layer. The zip
is the same bytes for the same versions, so a new layer version is published
only when `requirements.txt` changes. For a local `terraform plan`, run
`./build_layer.sh` first (the plan fails without it); for the tests,
`pip install boto3 -r requirements.txt`.

One-time setup:

1. **Google Cloud Console → APIs & Services → Credentials → Create
   credentials → OAuth client ID → Web application.** Under *Authorized
   JavaScript origins* add `https://setsunaya.com`, plus any other host the site
   is served from, and `http://localhost:4321` for `npm run dev`. No redirect
   URIs are needed. If asked, set up the OAuth consent screen as *External*
   with only the basic scopes (`openid`, `email`, `profile`).
2. **GitHub secret `TFVARS_LIFEGROWTH`** (see `infra/README.md`):
   - `google_client_id` = the client ID
   - `allowed_emails` = `["you@gmail.com"]`
3. **GitHub repo → Settings → Secrets and variables → Actions → Variables:**
   `GOOGLE_CLIENT_ID` = the same client ID. It's public by design, which is
   why it's a variable rather than a secret.

The client ID only identifies the app. The owner list and the users table are
what restrict access.

## Who can use what

- **Owners** = `allowed_emails` (Terraform, passed to the lambda as
  `OWNER_EMAILS`): every tool. They need no table entry, so a table problem
  can't lock them out.
- **Members** = items in the DynamoDB table `life-tracker-users`, keyed by
  lowercased email: `{ email, name, role: "member", tools: ["nutrition"] }`.
  On first sign-in the lambda stores the Google account ID (`sub`); after
  that, a different Google account using the same email is refused.
- **Per tool:** every request is mapped to its tool (`/nutrition`,
  `/checklist`, `/energy`, `/reach`, else `/tracker`) and checked before any data is
  read. A member only gets a tool that is in their `tools` **and** in
  `MULTI_USER_TOOLS` in `lambda_function.py`, the tools that keep each
  person's data separate. Today that's only `/nutrition` (per-user files,
  see below), so members can use nutrition and nothing else, and no member
  can ever reach an owner's single-user data (checklist, energy, tracker).
- Anything unset or unreachable (table errors included) fails closed. Table
  changes reach a warm lambda within ~60 s.
- `test_access.py` pins these rules down; CI runs it before every plan or
  apply of this stack (`python3 -m unittest discover -p 'test_*.py'` here,
  with boto3 and `requirements.txt` installed).

### What it costs

The access check adds almost nothing, and it never becomes the expensive part:

- **Owners:** an in-memory lookup of the owner emails. No AWS call.
- **Google token check** (everyone): checked locally against Google's keys,
  which are fetched about once an hour per warm lambda; each verified token
  is also cached until it expires. Nothing per request goes to Google.
- **Members:** one DynamoDB read of a tiny item (~5-10 ms), cached 60 s per
  warm lambda, so a burst of taps costs one read. Their first sign-in adds
  one write.
- **Money:** DynamoDB on-demand reads are roughly $0.13-0.25 per million and
  the extra ~10 ms of Lambda time is a fraction of a cent per million.
  500 people × 50 requests a day ≈ 750k requests a month: under $0.20 a month
  for the check even if every request missed the cache.
- **When it adds up:** only at tens of millions of requests a month, and by
  then API Gateway itself ($3.50 per million REST requests) costs ~20× more.
- **Per-user files:** one S3 read and one conditional write per save, the same
  as the single file before; a clash adds one extra read and write.

### Request limits (#196)

- **Shared:** API Gateway's stage throttle, `throttle_rate` 2/s steady and
  `throttle_burst` 30, for everyone together. It runs before the lambda, so
  it also caps the bill if someone floods the API: at 2/s that's at most
  ~5M requests, about $18 a month. Raise it only if many people use the
  tools at the same moment.
- **Per person:** the lambda gives each signed-in person `person_burst` 10
  requests at once, refilled at `person_rate` 1/s. Over that, it answers 429
  with `retry_after` before reading anything. Someone who isn't signed in
  is refused earlier and spends no one's budget.
- **The pages back off:** on any 429, `authFetch` pauses the whole tab for
  `retry_after` (or 1, 2, 4 s for API Gateway's own 429) and sends again, up
  to 3 times. A runaway tab slows itself down instead of using up the
  shared limit, and a burst of taps just arrives a moment later.
- **Limits of this:** the budget is counted per warm lambda, so a person
  running requests in parallel across N lambdas gets up to N budgets (the
  shared limit keeps N small). A deliberate flood from outside can still use
  up the shared limit; only AWS WAF (per-IP rules, ~$6+ a month) stops
  that before API Gateway. If an invited person misbehaves, disable them
  with `manage_users.py`.

### Sessions and removing someone (#189)

- **What a session is:** after a Google sign-in the API hands the page a
  session token of its own (response header `X-Setsuna-Session`, HS256,
  claims `sub`, `email`, `auth_time` = the Google sign-in). The page keeps it
  in `localStorage` (`setsuna_session`), so every tab and every reopen is
  signed in without asking Google. It lasts 30 days, is renewed at most once
  a day while in use, and never runs past 90 days from the Google sign-in;
  then Google signs them in again (silently when it can). The tools, talks
  and billing lambdas share the code (the "tool session" block, kept the
  same in all three; `test_session.py` checks) and the secret. Every request
  still runs the full access check below, so the session changes how often
  someone sees Google, not who gets in. The page also keeps a copy of the
  person's own data in `localStorage` (`tool_cache:*`), and the Google ID
  token in that tab's `sessionStorage` until the session arrives.
- **The session secret:** an SSM SecureString, `/setsuna/tools/session-secret`
  (variable `session_secret_parameter` in the lifegrowth, email-query and
  billing stacks), made by hand so it stays out of Terraform state. Until it
  exists, no sessions are issued or accepted and every page works as before
  (Google, per tab). To turn sessions on, once:

  ```
  aws ssm put-parameter --name /setsuna/tools/session-secret --type SecureString \
    --value "$(openssl rand -hex 32)"
  ```

  Warm lambdas read it within 10 minutes. Overwriting it (same command with
  `--overwrite`) ends every session, owners' too; each page then gets a 401,
  drops the session and signs in with Google again. Deleting it turns
  sessions off.
- **Calls:** each tool has an item in the invite table (`tool:nutrition`)
  with its calls in total and per month (`calls`, `calls_YYYY_MM`, UTC) and
  the last one, for the Usage tab on `/requests`; nothing says who called.
  AWS only counts per lambda, and three tools share one. Each person's item
  keeps just `last_used_at`, saved at most every 5 minutes. Owners have no invite, so theirs is an item with
  only that, which gives no access. Refused calls are left out. The tools and
  talks lambdas share the code (the "calls" block; `test_calls.py` checks),
  and the privacy page says what's kept.
- **Disabled, removed or purged while a page is open:** the next request
  gets 403 with `signed_out: true` (within ~60 s, the member cache), whether
  it carries a session or a Google token. The page then drops both, wipes
  its on-device copies, turns off Google's silent re-sign-in and shows the
  sign-in screen, and its other open tabs do the same (Sign out works the
  same way: one tab signs out every tab). A page left idle makes no
  requests, so it keeps showing what it already had until its next request
  or reload; nothing new reaches it.
- **Sign out everywhere:** `manage_users.py signout EMAIL` sets
  `tokens_after` on the invite; Google tokens issued before it, and sessions
  whose Google sign-in (`auth_time`, kept through renewals) was before it,
  get 401 with `signed_out: true`, so every open page signs out as above. They can sign
  in again with a click. Google's own session on a device is out of our
  reach: for a lost phone, have them also sign out of Google on it
  (Google Account → Security → Your devices), or it can sign straight back in.
  - *Not built, on purpose:* a self-service "sign out everywhere" button.
    Because of that Google session it would look stronger than it is; the
    admin command plus Google's device sign-out covers the real case.
  - *Owners* can't be signed out this way (they have no invite to hold the
    cutoff, so a table problem can't lock them out). Sign out on the device,
    or overwrite the session secret (above), which ends every session; then
    sign out of Google on the device too.
- **Removing someone in one step:** `manage_users.py purge EMAIL` (asks for
  the email to confirm, `--yes` skips). In order: disable them and sign them
  out, wait ~65 s for warm lambdas, remove what they shared from other
  people's checklist inboxes, delete their files (`users/<id>/*`) and their
  inbox, then the invite. If it stops partway, run it again. The backup is
  the bucket's history: deleted files stay restorable for 90 days, as the
  privacy page promises, then are gone. Nothing is copied off AWS, since a
  local copy would outlive that promise. It prints the
  `restore ... --file ...` commands for that window.
  - Items *other* people shared with them stay in those people's lists
    (their data, not the removed person's). A later save by a sharer can
    write a new inbox for the removed email; nobody can read it unless that
    email is invited again.

### Other sign-in methods (#189): not needed for now

Google only. Everyone invited so far has a Google account, and the invite
list (not the sign-in) is what controls access. Adding Apple or email links
would mean a second identity per person, account linking and a sign-in
service to run. Revisit if someone without a Google account needs in. Then
compare Cognito (managed, does Apple/Google/email codes, ID tokens the
lambda would check with this same JWKS code) against adding Apple's JWKS
next to Google's. Cognito is the likely pick at that point.

### Adding a person

See [PEOPLE.md](PEOPLE.md): inviting someone, Google sign-in, sharing
checklist items with them, and the `manage_users.py` commands.

### Recovering someone's data

Every save makes a new version of the person's file, and the bucket keeps
replaced versions for 90 days. After an accidental "Delete all my data" (or
any bad save):

1. `manage_users.py versions them@gmail.com` (or their account ID from
   `manage_users.py files`; the owner's folder is the one with no email)
   lists versions newest first, with day counts and the reset marked.
2. `manage_users.py restore them@gmail.com <VERSION_ID>` copies that version
   back as the current file. The version it replaces stays in the history,
   so a restore can be undone the same way. The next page load shows it.

## Privacy page: keep it matching the infra

`/privacy` (`content/posts/privacy.html`, the `#tools` section) tells people
what the tools keep and for how long; every tool page links to it. Its
numbers come from here, so change both together:

| The page says | Where it comes from |
|---|---|
| Earlier versions of a save kept 90 days | bucket lifecycle `expire-old-versions` (`s3_tracker.tf`) |
| Invite list backups go back 35 days | DynamoDB point-in-time recovery (`users.tf`) |
| Logs keep error types only, 30 days | the lambda's `print`s and `aws_cloudwatch_log_group.life_tracker_lambda` |
| Talk lists: backups 35 days, logs 30 days | `infra/email-query` (PITR, its log group) |
| Encrypted at rest, US, never public | bucket SSE + public access block, `us-east-1` |
| Talk sign-ups and tools get the same protections (`#protection`) | this stack and `infra/email-query` (DynamoDB, encrypted and private by default, `us-east-1`); keep both true |
| Signing out wipes the copy kept in the browser | `endSession()` / `clearCaches()` in `web/tracker/render.ts` |

## Nutrition checklist (`/nutrition`)

A second tool on the same API and lambda (routed by path), so it shares the
sign-in and the private bucket.

- **Knowledge** (items, nutrients per serving, "why" notes, targets,
  modules, presets, notes) lives in the repo at `content/nutrition/`. `npm run build` validates
  it (`scripts/build-nutrition.mjs`) into `build/nutrition_knowledge.json`, and
  CI uploads that to the bucket on deploy.
- **Personal data** is one file per person, `users/<Google account ID>/nutrition.json`:
  `{version, days, profile, settings, metadata}`. The key comes only from the
  verified sign-in, never from the request. Each log entry keeps a copy of
  the item's nutrients, so editing the plan later doesn't change history.
  - **Targets come in layers** (`effective_settings` in the lambda): the
    general `targets` in `plan.yaml` -> the preset's base (Adult man /
    Adult woman) -> the targets of each module that's on (stones adds
    oxalate and Ca:Ox) -> each goal (Build muscle, Lower sodium, Kidney
    stones) -> the person's own. All of it is set on My Plan.
  - `settings.preset`: `{base, goals}`, the starting point (absent = the
    general numbers).
  - `settings.targets`: the person's own targets, e.g. `{"fiber_g": {"min": 30}}`
    (`min`/`max` or `min_per_lb`/`max_per_lb`; `{}` = no target).
  - `settings.modules`: modules switched on or off by hand (otherwise the
    goals decide): `stones` (oxalate / Ca:Ox checks and stone wording),
    `muscle` (per-meal protein hints).
  - `settings.tracking`: nutrients switched on or off by hand (omega-3
    starts off). An untracked nutrient has no target and leaves the page.
  - "Reset to preset" (`reset: "preset"`) clears targets, modules and tracking.
  - `settings.ui`: page settings, so they follow the person across devices:
    `chart` (the 1-8 nutrients the charts offer), `past_meals`,
    `weight_unit` (lb/kg) and `fluid_unit` (oz/ml; stored values stay lb
    and oz), `wake`/`sleep` (HH:MM, for fluid pacing) and `sitting_min`
    (the meal window, 15-120, default 45).
  - Files from before presets (version 3) keep the owner's stones module
    on; a member's stored "off" was only the default and is dropped.
  - The old single file `nutrition_data.json` is copied to the owner's file
    the first time an owner opens the page (`metadata.migrated_from`), and
    left as it was as a backup.
- **Saves are conditional:** the lambda reads the file and its ETag, applies
  the action, and writes with `If-Match` (or `If-None-Match: *` for a new
  file). If another save landed in between (a second device or tab), S3
  refuses with 412 and the lambda re-reads, re-applies and tries again (3
  attempts in all, then 409 "try again"). One page already sends its saves one at a
  time.
- **Your data** (My Plan tab, always last): *Download my data* is `GET /nutrition?export=1`,
  the person's own file as JSON. *Delete all my data* is the
  `delete_all_data` action with `confirm: "delete"`; it replaces the
  file with an empty one (so the old file is never copied back), and earlier
  versions expire with the bucket's 90-day rule.
- **Notes** (`/nutrition-notes`, `GET /nutrition?notes=1`): `knowledge.md`
  is for everyone, `module-<name>.md` shows while that module is on, and
  `reference.md` is the owner's own (owners only). Each food's long `notes`
  are also only sent to owners; everyone gets the short serving and tip.
- `test_nutrition_storage.py` covers isolation, the migrations, presets and
  layers, own targets, tracking, reset, clashing saves, export, delete, past
  meals, settings and the notes.

POST actions:
- `log` `{date, item_id, servings, at}`: set one item's servings for the day
  (a tap; `at` is now on today, null otherwise).
- `log_meal` `{date, at, items: [{item_id, servings}]}`: a past meal, every
  item's servings *added* at one time, in one save. All items are checked
  before any change (unknown item, or a day's total over 50, refuses it all).
- `save_settings` `{preset?, targets?, modules?, tracking?, reset?, ui?}`:
  only what's sent changes; `null` for a target, module or nutrient goes
  back to the preset's.
- `note`, `save_profile` `{weight_lb}`, `delete_all_data`.

## Checklist (`/checklist`)

Recurring life maintenance, on the same lambda and sign-in. Everything,
the items included, lives in the private bucket; the repo holds only the
generic page and code. Each person who uses it (owners, and members whose
invite lists `checklist`) has a private list in `users/<id>/checklist.json`.
The owner's started as a copy of the old single-user `checklist_data.json`,
which is left in place. To load a starting list once, keep it in the
gitignored `private/checklist-seed.json` and run
`python3 scripts/seed-checklist.py --s3` (or `--local` for
`npm run dev:local`). It writes `checklist_data.json`, so it only takes
effect for an owner who hasn't opened the checklist yet. It refuses to
replace a list that already has items.

**Sharing (view-only).** In the editor, "Share with" takes an email. The
item keeps every email typed, and the answer is the same whether or not it
uses the checklist, so sharing can't show who's a member; only emails on the
invite list (never sent to the page) get a copy. A recipient sees nothing of a
new sharer's items, only their name and how many, until they choose "Show
them" (or "No thanks"): the `share_from` action keeps that choice in their own
file. People you've shared with are
kept in your own file as `contacts` (newest first, up to 30, emails only) and offered as
"Shared with before"; `forget_contact` removes one. Ticking a person sends them the item's name and
whether it's open (its recurrence and last check-off); its notes and full
check-off history go along only if ticked as well. They see it under
"Shared with you", with no way to change it. The copy lives in their inbox,
`shared/<hash of email>/checklist.json`, and is rewritten whenever the
sharer saves anything, so it follows edits, check-offs, OBE and
un-sharing. Archived items drop out, except a done or OBE one-off, which
stays visible for 7 days. How to add someone and share with them:
[PEOPLE.md](PEOPLE.md).

POST actions: `save_item`, `share_from`, `done`, `undo_done`, `obe`, `archive`, `delete_item`,
`save_space`, `archive_space`, `delete_space`, `import_items`, `forget_contact`.
`GET /checklist?export=1` returns your own file as it's stored (the
"Download my checklist" button), without shared copies or people. *Delete all
my data* (`delete_all_data`, typed confirmation) clears the copies others have
first, then the list. Both work after someone's access ends, for nutrition too.
What they shared stops showing to others while they have no access.

**Spaces.** A space is a bigger effort kept out of the everyday list: one
row on the main checklist ("4 open · 1 waiting · next due Dec 20") that
opens into its own view of the same page, with a back button (the browser's
Back works too, and the address is `#space=<id>`). It's the same list and
the same code underneath: an item with a `space` id shows only inside that
space, and everything else (rows, Later, by area, History, archive) works
on whichever list is open. Spaces live in the same `checklist.json`, under
`spaces`. A space has a name, a description and links, and can be archived
(it moves to Archived on the main view) or deleted once it's empty.

Items can also carry, optionally:
- a short **code** (`A2`, `D1`), unique within its list, shown before the
  name and sortable with the "By code" view;
- a **status** on one-offs: in progress, or waiting (on someone);
  checking off or OBE clears it;
- **links** (label and address), shown as chips that open in a new tab.

**Import** (inside a space) takes a JSON list of one-offs, shows what
would be new or changed, and then adds or updates by code in one save.
It never deletes. Keep import files with real items out of the repo.

Older pages and files keep working: none of these fields is required,
saving from a page that doesn't know them leaves them alone, and shared
copies don't carry them.

**Monthly** items have a due day (the 1st to the 31st, or counted from the
month's end) and show up a set number of days before it. One that isn't
checked off by its due day stays open: it moves to the top of the list and
reads "overdue by N days" in deep amber (never red) until it's checked off,
and then it waits, green, until next month's lead-in. One check-off covers
any months missed before it. Items saved as the older "monthly window"
(`{type: window, from, to}`) keep working the same way (open on `from`, due
on `to`) and are saved as monthly the next time they're edited.

One-offs can be let go as **OBE** ("overtaken by events") instead of being
checked off: a calm lavender tone and a wave mark, never a ✕ or red. The
row drifts up and fades, the item moves to Archived ("OBE · Dec 9"), and
History shows it without counting it as a check-off. Undo or Unarchive
brings it back.

Item shape and recurrence rules are documented above `CHECKLIST_FILE` in
`lambda_function.py`.

### Ideas (not built yet)

- **Checklist ↔ energy.** Show the current energy running total while
  choosing what to do (from the original plan). Timestamps on both are
  UTC so they can be lined up.

## Energy check-in (`/energy`)

Quick check-ins of how connected I feel, compared to the last one: a step
from -2 to +2, a flow yes/no beside it, optional note and texture. The
first check-in ever is the 0 anchor; the running total is the sum of the
steps. Stored in `energy_data.json` in the private bucket. Check-ins can be
deleted (the page asks twice) but not edited or backdated.

POST actions: `checkin`, `delete`.

## Reach (`/reach`, #263)

A map of what reaches you from social sites and chats, from counts only. You're
in the middle, and the closer a place is, the louder it reaches you (the map
in [Letter 1](../../web/pages/commons/letters/the-future-is-where-you-are.astro),
drawn from your own numbers). You choose where you'd like a place (nearer,
farther, road closed), and later downloads show what it was before and is since.

The page reads a data download in the browser (Instagram's "Download your
information" in JSON, Google Takeout's YouTube watch history, WhatsApp's
"Export chat") and sends only how many things arrived each day from each
source. Each person's file is `users/<account id>/reach.json`; the comment
above `REACH_SOURCES` in `lambda_function.py` gives its layout.

- **No names on the server.** Accounts, channels and chats are sent as
  16-hex ids, an HMAC of the name under a secret that stays on the device,
  beside the names, groups, choices and places added by hand. Those live in
  the browser's storage (`reach_local:<email>`), not in a `tool_cache:` key,
  so signing out doesn't wipe them. *Delete all my Reach data* can.
- **No double counting.** An import replaces the days it covers: the whole
  source, or one WhatsApp chat. Its first and last days can be partial, so
  on those the larger count wins, unless the same range is sent again (a
  correction). One press of Save is one request, kept whole or not at all.
- **One secret per account.** `key` marks which device's secret made the ids.
  Another device's import is refused (409, `other_device`) until its names
  are restored, or the counts deleted, since its ids would never match.
- **Backup (optional).** `backup` keeps what the device keeps, gzipped, as one
  string in the person's file so they can move devices; `delete_backup`
  removes it (old versions of the file expire after 90 days, as for every
  tool). Plain GETs leave it out (`backup_at` only).
- **Uneven downloads.** Rates divide by the days a site's downloads cover, so
  two weeks of Instagram in a 90-day view isn't averaged over 90 days.

POST actions: `import` (`key`, and `imports`: a list of `source`, `from`, `to`,
`days`, and `chat` for WhatsApp), `delete_source`, `backup`, `delete_backup`,
`delete_all_data` (with `confirm: "delete"`). `GET ?export=1` downloads the
whole file, also after access ends.

Members can use it (it's in `MULTI_USER_TOOLS`), but it isn't in the billing
stack's `tools`, so nobody can request or buy it yet. The owner, and anyone
added with `manage_users.py add ... --tools reach`, can use it.

### Where the code is, and checking a change

| File | What |
|---|---|
| `web/tracker/reach.html` | the page: saving, choices, what the device keeps |
| `web/tracker/reach-core.js` | reads the downloads, works out the numbers |
| `web/tracker/reach-views.js` | draws the map, the day and the chart, as SVG |
| `scripts/reach/samples.mjs` | made-up downloads whose right answers are known |

```
npm run reach:test       # reading and counting, against the made-up downloads (also in CI)
npm run reach:samples    # writes a set to build/reach-samples, to try on the page
npm run reach:stress     # how big and slow it gets for a light, typical and heavy person
npm run tools-css && npm run reach:check   # uses the page in a browser against this lambda
```

When a site changes its format, add the new layout to `samples.mjs` with
invented names, never a real download.

## Architecture

- **Frontend**: Static HTML/CSS/JavaScript form
- **Backend**: AWS Lambda function
- **Storage**: JSON file in S3 bucket
- **API**: API Gateway for HTTP endpoints

## Data Model

### 1. Interactions
Primary data stream for notable interactions.

```json
{
  "interaction_id": "unique_id",
  "date": "2025-01-15T10:30:00",
  "context_tags": ["work", "meeting", "stress"],
  "energy_delta": -2,
  "alignment_score": 3,
  "interference_score": 7,
  "note": "Optional short note",
  "created_at": "2025-01-15T10:35:00Z"
}
```

### 2. Value Statements
Compounding engine for patterns and meaningful moments.

```json
{
  "value_id": "unique_id",
  "date_created": "2025-01-15T10:30:00",
  "statement": "I will protect my morning energy for deep work",
  "category": "energy",
  "confidence": 4,
  "source_interaction_id": "optional_interaction_id",
  "last_applied_date": null,
  "created_at": "2025-01-15T10:35:00Z"
}
```

### 3. Selections
Drift protection layer for recurring commitments.

```json
{
  "selection_id": "unique_id",
  "date_committed": "2025-01-15",
  "commitment_name": "Learn Python",
  "expected_gain": "skill",
  "review_date": "2025-04-15",
  "notes": "Optional notes",
  "created_at": "2025-01-15T10:35:00Z"
}
```

## Setup Instructions

### 1. Deploy Infrastructure

```bash
# Navigate to terraform directory
cd infra/lifegrowth

# Initialize Terraform
terraform init

# Plan and apply
terraform plan
terraform apply
```

### 2. Deploy Lambda Function

```bash
# Create zip file
zip lambda_function.zip lambda_function.py

# Update the API endpoint in tracker.html
# Replace YOUR_LAMBDA_ENDPOINT_HERE with the actual API Gateway URL from Terraform output
```

### 3. Configure Frontend

Edit `static/tracker.html` and replace:
```javascript
const API_ENDPOINT = 'YOUR_LAMBDA_ENDPOINT_HERE';
```

With your actual API Gateway URL from Terraform output.

### 4. Test the Application

Open `static/tracker.html` in a web browser and test all three forms.

## API Endpoints

### POST /tracker
Submit new data (interactions, value statements, or selections)

Request body:
```json
{
  "type": "interactions|value_statements|selections",
  "data": { ... }
}
```

### GET /tracker
Retrieve existing data

Query parameters:
- `type` (optional): Filter by data type

## File Structure

```
├── static/
│   └── tracker.html              # Frontend form
├── lambda_function.py            # AWS Lambda backend
├── infra/lifegrowth/
│   └── s3_tracker.tf            # Infrastructure as code
└── README_TRACKER.md            # This file
```

## Security Considerations

- Every GET/POST needs a Google ID token for an allow-listed account (see Sign-in)
- Data lives in its own bucket (`data_bucket_name`) with all public access blocked,
  SSE-S3 encryption, and versioning (old versions expire after 90 days)
- Lambda function has minimal required permissions (get/put on the data file's bucket only)
- The API Gateway methods themselves are open (`authorization = "NONE"`); auth happens in the lambda

## Scaling Considerations

- S3 versioning enabled for data backup
- Lambda timeout set to 30 seconds
- Can add CloudFront distribution for static files
- Can add DynamoDB for higher throughput needs

## Future Enhancements

- Data visualization dashboard
- Automated pattern detection
- Export functionality
- Mobile app integration
- Advanced analytics and insights

## Local Development

For local testing, you can run a simple Flask server:

```python
# test_server.py
from flask import Flask, request, jsonify
import json
import os

app = Flask(__name__)

@app.route('/tracker', methods=['GET', 'POST', 'OPTIONS'])
def tracker():
    if request.method == 'OPTIONS':
        return '', 200
    
    if request.method == 'POST':
        data = request.json
        # Save to local file for testing
        with open('test_data.json', 'a') as f:
            f.write(json.dumps(data) + '\n')
        return jsonify({'message': 'Data saved locally'})
    
    if request.method == 'GET':
        # Return test data
        return jsonify({'interactions': [], 'value_statements': [], 'selections': []})

if __name__ == '__main__':
    app.run(port=5000)
```

Run with:
```bash
pip install flask
python test_server.py
```

Then update `tracker.html` to use `http://localhost:5000/tracker` as the API endpoint for local testing.
