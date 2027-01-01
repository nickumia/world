# passaround: email lists for talk materials

At the end of a talk, show a QR code. People scan it, leave their email,
and later get the slides and materials. Each talk has its own list.

The tool is **Passaround**, which lives in its own repo,
[nickumia/passaround](https://github.com/nickumia/passaround), so anyone can
fork and run it. This site pins one commit of it in two places, which move
together: `package.json` (the pages) and the module `ref` in `main.tf` (the
lambda and its AWS resources). Fixes to the tool go there first, then the pin
moves here.

- **`/talk?t=<slug>`**: the public form (Passaround's `web/talk-form.html`,
  in this site's layout by `web/pages/talk.astro`). One static
  page serves every talk, so a new talk needs no deploy.
- **`/talks`**: private, behind Google sign-in (Passaround's `web/talks.html`,
  with this site's header and sign-in by `web/pages/talks.html.ts`).
  You create talks, show the QR full screen, close or reopen sign-ups, copy
  the emails for Bcc or download a CSV, and delete the list once the
  materials have gone out.
- **API**: Passaround's `api/passaround.py` on its own Lambda (still named
  `email_query_api`) behind an API Gateway HTTP API,
  storing data in three DynamoDB tables (`email-query-talks`,
  `email-query-signups`, `setsuna-talk-logos`). Its IAM role can reach only those tables, never the
  lifegrowth data bucket.

This stack was called `email-query` until Passaround moved out. Its AWS
resources, state file and the local `.dev-data/email-query.json` keep that
name: renaming the tables or the lambda would replace them, and other stacks
look the API and lambda up by name.

Nothing here ever sends email. You send the materials yourself.

## Abuse limits

| Limit | Where |
|---|---|
| Throttling: 10 req/s steady, 50 burst across the API; `/talks` 2/s, 10 burst | API Gateway stage (`throttle_rate`, `throttle_burst`) |
| Talk must exist, be open, and not be past `closes_at` (default 7 days, max 60) | lambda + DynamoDB condition |
| Slugs end in 5 random characters, so nobody can guess a talk they weren't at | lambda |
| Per-talk cap (default 500, max 5000), checked in the same transaction that adds the email | DynamoDB transaction |
| Signed ticket from the form's GET must come back 3 s to 4 h later, for the same talk | lambda (`TICKET_SECRET`) |
| Hidden honeypot field: if it's filled in, the request looks successful and nothing is stored | lambda + form |
| Email format, 254-char email, 100-char name, 2 KB body | lambda |
| Browser calls only from setsunaya.com and, until it retires, kamutiv.com (+ localhost) | CORS (`cors_origins`) |
| A repeat sign-up looks the same as a new one (no checking who is on a list) | lambda |
| Logo: 60 KB, PNG/JPEG/WebP checked by its bytes (no SVG), set only by the talk's host; the page shrinks it first | lambda + `/talks` |
| Emails never logged; logs kept 30 days | lambda + log group |

The throttle applies to the whole API, not per caller. Per-IP limits would
need AWS WAF, which HTTP APIs don't support (it would mean a REST API plus
at least $5–6 a month). The cap and the closing date bound the damage instead.

## Deploy

Terraform runs in GitHub Actions through `.github/workflows/infra.yml` (plan
on PRs, apply on main, per changed stack), with state `email-query.tfstate` (its name from before this stack was renamed) in
the S3 state bucket (see `infra/README.md`). Setup:

1. Secret `TFVARS_PASSAROUND` (the old name, `TFVARS_EMAIL_QUERY`, still works): `google_client_id` (same value as lifegrowth)
   and `allowed_emails`, e.g. `["you@example.com"]`.
2. After the first apply, copy the `api_endpoint` output into the GitHub
   **variable** `PASSAROUND_ENDPOINT` (or the old `EMAIL_QUERY_ENDPOINT`), then rerun the site deploy so
   `/talk` and `/talks` point at it.

**Who hosts talks (#229):** owners (`allowed_emails`), plus members whose
invite in the tools' table (`life-tracker-users`) lists the `talks` tool:
`manage_users.py add EMAIL --tools nutrition,talks`. Each talk records its
host's Google account ID. Everyone sees, changes and deletes only their own
talks; someone else's answers 404. Talks from before hosts count as the
owners'. Members get the same account binding, `disable`/`signout` and
`signed_out` behaviour as in the tools, and `manage_users.py purge` deletes
the talks they host along with their sign-up lists. The lambda reads that
table (GetItem) and binds an account ID on first sign-in (UpdateItem), and
nothing else of the lifegrowth stack. Listing scans the talks table and
filters by host, which is fine into the thousands of talks; add an index on
`host` past that.

**When a host's access ends** (plan over, revoked, disabled): their forms stop
taking sign-ups within a minute (`host_active`, from the `host_email` kept on
each talk; talks from before it get one when their host next opens the tool).
Signing in still lets them download everything (`GET /talks?export=1`) or
delete everything (`delete_all_data`), as in the other tools, and nothing
else. A disabled account gets neither.

Sign-in on `/talks` is checked inside the lambda with PyJWT against Google's
published keys (as in `infra/lifegrowth`, #189). PyJWT + cryptography come
from the `setsuna-talks-deps` layer, pinned in `requirements.txt` (keep it in
step with Passaround's `api/requirements.txt`); CI runs `build_layer.sh`
before each plan, and a local `terraform plan` needs it run first. The
lambda's tests live with it in the Passaround repo.

## Local

`npm run dev:local` serves `/signup` and `/talks` from Passaround's lambda
(in `node_modules/passaround`, after `npm install`) on :5000,
with data in `.dev-data/email-query.json` and sign-in skipped.
