# email-query: email lists for talk materials

At the end of a talk, show a QR code. People scan it, leave their email,
and later get the slides and materials. Each talk has its own list.

- **`/talk?t=<slug>`**: the public form (`web/pages/talk.astro`). One static
  page serves every talk, so a new talk needs no deploy.
- **`/talks`**: private, behind Google sign-in (`web/tracker/talks.html`).
  You create talks, show the QR full screen, close or reopen sign-ups, copy
  the emails for Bcc or download a CSV, and delete the list once the
  materials have gone out.
- **API**: `email_query.py` on its own Lambda behind an API Gateway HTTP API,
  storing data in two DynamoDB tables (`email-query-talks`,
  `email-query-signups`). Its IAM role can reach only those tables, never the
  lifegrowth data bucket.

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
| Emails never logged; logs kept 30 days | lambda + log group |

The throttle applies to the whole API, not per caller. Per-IP limits would
need AWS WAF, which HTTP APIs don't support (it would mean a REST API plus
at least $5–6 a month). The cap and the closing date bound the damage instead.

## Deploy

Terraform runs in Terraform Cloud, workspace **`kamutiv/email-query`**,
through `.github/workflows/infra.yml` (plan on PRs, apply on main, per changed stack).
One-time setup, before the first PR plan:

1. In TF Cloud, create the workspace `email-query` (CLI-driven) and set its
   Terraform version to **1.17.3** to match CI.
2. Give it AWS credentials, the same way `lifegrowth` has them (variable set
   or env vars `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`).
3. Terraform variables: `google_client_id` (same value as lifegrowth) and
   `allowed_emails` (HCL, sensitive), e.g. `["you@example.com"]`.
4. After the first apply, copy the `api_endpoint` output into the GitHub
   **variable** `EMAIL_QUERY_ENDPOINT`, then rerun the site deploy so
   `/talk` and `/talks` point at it.

## Local

`npm run dev:local` serves `/signup` and `/talks` from this lambda on :5000,
with data in `.dev-data/email-query.json` and sign-in skipped.
