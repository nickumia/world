# billing: tool access requests and Stripe

Invite-only, approve-first access to the tools (#232). People pick from a
grid on `/join`: any of the tools they were approved for, monthly or yearly,
and pay once for what they picked (with a tier price for two or more).

```
/request form ──> pending ──(owner approves on /requests)──> approved
                                                               │ email: one link to /join
                                     one reminder, then lapse  │ (grid: tools, tiers,
                                                               v  monthly or yearly)
                     Stripe Checkout (hosted) ──webhook──> active: tools added to the invite
                                                               │
             subscription ends (cancelled in the portal) ──────┤──> its tools come off
             owner revokes on /requests ───────────────────────┘──> cancel + prorated refund
```

| Route | Who | What |
|---|---|---|
| `GET/POST /request` | anyone | the form's tools and reasons; send a request (signed ticket, honeypot, throttled) |
| `GET/POST /requests` | owners (Google sign-in, `allowed_emails`) | list requests, and everyone with access (the People tab: owners and the whole invite table, people added with `manage_users.py` included, with when each last used a tool; the Usage tab: calls to each tool this month, last month and a day on average); `approve`, `deny`, `revoke`, `resend` |
| `GET /offer` | the `/join` page (signed link from the approval email) | the approved tools, single and tier prices, and what's already paid |
| `POST /checkout` | the `/join` page | makes (or reuses) one Checkout Session for the picks and plan; one open page per invite, so nobody pays twice |
| `GET/POST /codes` | owners | list, make, turn off or on invite links and group codes |
| `GET/POST /invite` | the `/invite` page (Google sign-in to use one) | what a link or code is for; use it: an approved request and straight to Stripe |
| `GET /portal` | link in the welcome email | Stripe's customer portal: card, invoices, cancel at period end |
| `GET/POST /plan` | the `/manage` page (signed link from the welcome email) | the person's plans; `drop`, `undo` or `swap` a tool |
| `GET /my-plan` | the tools' top bar (Google sign-in) | the signed-in person's `/manage` link, or none if they pay for nothing |
| `POST /stripe/webhook` | Stripe | checks the signature, then re-reads the session or subscription from Stripe before acting |
| scheduled, daily | EventBridge | sends the one reminder, then lapses unpaid approvals, and closes dropped tools once their plan has renewed |

Emails go through SES from `invites@setsunaya.com`, with replies to
`hello@setsunaya.com`: got your request, approved (link to `/join`), reminder,
decline, welcome (manage and portal links), revoked (refund amount). The owner gets a
short "new tool request" note.

Refunds on revoke: a monthly subscription gets its current month back in
full; a yearly one gets back the months not yet started, counting the month
in progress as unused. Someone who cancels in the portal keeps the tool to
the end of the period they paid for, with no refund.

## Invite links and group codes

For people you've already said yes to, the Invites tab on `/requests`
makes the approval ahead of time, so they skip the form and the wait:

- **Personal link:** one tool, one person. The first Google account that
  uses it gets it; nobody else can after that. It works for 30 days
  (`invite_link_days`) unless you turn it off.
- **Group code:** one tool, a number of people and a last day, like
  Looseleaf for Spirit Team, 20 people, through January. Each person gets
  their own subscription on their own Google account. Leave the code empty
  for a made-up one (8 letters and numbers, no 0/O or 1/I), or type your
  own (6 to 20 letters, numbers or dashes; anyone can type a short one, so
  a made-up one is safer).

Both open `setsunaya.com/invite?c=...`: they pick monthly or yearly, sign
in with Google and pay on Stripe's page. Using one makes an approved
request (reason "Personal invite link" or "Group code", your note on who
it's for), so it shows under Accepted, gets the usual reminder if they
don't pay, and payment, `/manage`, revoke and refunds all work as before.
You get a short "Invite used" email each time one is used.

- Someone already paying monthly (or yearly) who picks the same period
  goes to `/join`, which shows the new price before adding the tool.
- Someone who already has the tool (paid or free), an owner, a disabled
  invite, or someone you denied or revoked uses up no place.
- If their try lapses unpaid, the same link opens it again for them while
  the link itself still works.
- Turning a link or code off stops new people; those who already used it
  keep their place and can still pay until their payment link expires.
- A tool closed to new invites can't get a new link or code, and its group
  codes stop working until it opens again. A personal link made before
  closing still works, like a request approved before closing.

## Closing a tool to new invites

`closed_tools` in `TFVARS_BILLING` lists tools that aren't taking new people.
The request form shows them greyed out with "Not taking new people right
now" and refuses them. Nothing else changes: people who already have the
tool keep it, renewals and plan changes work, and a request you approved
before closing it can still be paid for. Nutrition starts closed. Locally,
the same list is `"closed"` in `.dev-data/billing-config.json`.

## Tiers (any two, all three)

`tiers` in `TFVARS_BILLING` (see `terraform.tfvars.example`) sets one price
for buying N tools in one checkout. Ticking two tools on `/join` then costs
the "2" price, not two single prices. None are set until you add them, so
those prices live in that secret, not in the repo.

Adding a tool later: someone who already pays monthly (or yearly) and gets
another tool approved sees on `/join` that it joins their plan. Stripe moves
the plan to the tier price for the new total and charges the difference for
the rest of the current month or year, on the card already on file. If that
charge fails or the bank wants to check it, they get a normal Checkout page
instead. Picking the other billing period makes a separate plan. Revoke
cancels a whole plan, so it ends every tool on it, including ones added from
a later request, and refunds what was paid for the current period.

## Changing tools (/manage)

The welcome email links `/manage`, which lists every plan the person pays
for. On a plan with two or more tools they can:

- **Drop a tool:** it stays open until the plan renews, which is then billed
  at the price for what's left (the tier or single price). Nothing is
  refunded, since Stripe keeps its fee on refunds. **Undo** puts it back
  before then. The daily run, or Stripe's renewal webhook, closes it.
- **Swap a tool** for one you approved that they haven't paid for: same
  number of tools, so the same price, and nothing is charged. The old tool
  closes and the new one opens at once.

A plan with one tool is cancelled in Stripe's portal instead. Data is never
deleted when a tool closes, and the tools let someone without access still
download what they saved, or delete it for good.

## Free access stays manual

Payment is one way onto the invite table, not the only one. Give anyone
(yourself included) free access exactly as before:

```sh
python infra/lifegrowth/manage_users.py add someone@gmail.com --name "Their name" --tools checklist,nutrition
```

Tools that payment opened are recorded in the invite's `billed` set
(`manage_users.py list` marks them with `$`). Stripe only ever removes those:
a tool given by hand, and owners in `allowed_emails`, are never expired,
revoked or refunded. `add` keeps any paid tools on the invite.

- To make a paying person's tool free, revoke them on `/requests` first
  (cancels and refunds), then `add` the tool by hand.
- `manage_users.py remove` or `disable` doesn't touch their subscription:
  revoke on `/requests` for anyone who pays.

## What goes where

Keys are secrets; anything the site's pages need to know, like an address,
is a variable. Sandbox keys start `rk_test_`, live ones `rk_live_`.

| Name | Where | Value |
|---|---|---|
| `/setsuna/billing/stripe-secret-key` | AWS Parameter Store, SecureString | Restricted key for the billing server. Write: Checkout Sessions, Customers, Subscriptions, Invoices, Refunds, Customer portal. Read: Prices, Products, Invoice Payments (if listed on its own) |
| `STRIPE_API_KEY` | GitHub repository secret | Restricted key for plans. Read: Products, Prices, Webhook Endpoints, Customer portal |
| `STRIPE_API_KEY` | GitHub `production` environment secret | Restricted key for applies. Write: Products, Prices, Webhook Endpoints, Customer portal |
| `TFVARS_BILLING` | GitHub repository secret | `google_client_id`, `allowed_emails`, `tiers`, and `stripe_mode` (`"test"` or `"live"`) |
| `BILLING_ENDPOINT` | GitHub repository **variable** | The billing deploy's `api_endpoint` output; the site needs a rebuild after it changes |

## Setting it up

All in the Stripe sandbox first (`stripe_mode = "test"`, the default).

1. **The lambda's Stripe key**, in AWS Systems Manager → Parameter Store →
   Create parameter: name `/setsuna/billing/stripe-secret-key`, type
   SecureString, value a restricted key. Make the key in the Stripe Dashboard
   → Developers → API keys → Create restricted key, with:
   - Write: Checkout Sessions, Customers, Subscriptions, Refunds, Customer
     portal, Invoices (previewing the price of adding a tool is a POST)
   - Read: Invoice Payments (if listed separately), Prices, Products

   If a sandbox run fails with a permission error, the key's request log
   (API keys → ⋯ → View request logs) names the call that was refused.

   The lambda refuses a key whose mode (test or live) doesn't match
   `stripe_mode`.
2. **Terraform's Stripe keys**, as GitHub secrets named `STRIPE_API_KEY`
   (the provider reads that variable):
   - Repository secret (plans on pull requests): a restricted key with Read on
     Products, Prices, Webhook Endpoints and Customer portal.
   - `production` environment secret (applies): a restricted key with Write
     on the same four. The environment's value wins during applies.
3. **`TFVARS_BILLING`** repository secret, from `terraform.tfvars.example`.
4. After the first apply, set the GitHub **variable** `BILLING_ENDPOINT` to
   the `api_endpoint` output, so the site build points `/request` and
   `/requests` at it.

Terraform makes the products, prices (with lookup keys), the webhook endpoint
and the portal settings; nothing is set up by hand in the Dashboard. The
webhook's signing secret comes back only when the endpoint is created, so
Terraform passes it straight to the lambda.

Before going live, run the whole flow in the sandbox with Stripe's test
card `4242 4242 4242 4242`: request, approve, pay monthly and yearly, two tools at once, cancel
in the portal, revoke and check the refund, and let one link lapse.

## Run it locally against the sandbox

`npm run dev:local` runs this lambda on your machine with your Stripe
sandbox, so you can click through the whole flow before deploying. Nothing
touches AWS: requests go to `.dev-data/billing-requests.json`, paid tools to
`.dev-data/members.json`, and emails print in the terminal. There are no
webhooks locally; the dev server re-reads open checkouts and subscriptions
from Stripe every few seconds instead.

1. Install the lambda's Python packages once:

   ```
   python3 -m pip install -r infra/billing/requirements.txt
   ```

2. Get the sandbox secret key: in the Stripe Dashboard, switch to the
   **Setsuna sandbox** (account menu, top left), then **Developers → API
   keys**, and reveal the **Secret key**. It starts with `sk_test_`. A live
   key (`sk_live_`) is refused.

3. Put it in your terminal session only, never in a file in the repo, and
   start the site. `read -s` keeps it out of your shell history:

   ```
   read -rsp 'Stripe sandbox key: ' STRIPE_SANDBOX_KEY && export STRIPE_SANDBOX_KEY
   npm run dev:local
   ```

   The first start makes the sandbox prices (lookup keys starting `dev_`)
   and a portal configuration, and writes `.dev-data/billing-config.json`.
   Without the key, the rest of the site still runs and billing answers
   "Billing is off".

4. Click through it:
   - <http://localhost:4321/request>: send a request (it waits 3 seconds
     before it accepts the form, like the live one).
   - <http://localhost:4321/requests>: approve it. You're the owner locally.
   - The approval email prints in the terminal with the `/join` link. Open
     it, tick tools, pick monthly or yearly, and pay with the test card
     `4242 4242 4242 4242`, any future date, any CVC and any ZIP.
   - Within about ten seconds the welcome email prints and the tools are in
     `.dev-data/members.json`. To use them as that person, restart with
     `npm run dev:local -- --as their@email`.
   - To try adding a tool later, send a second request with the same email
     for another tool, approve it, and open its `/join` link: it offers to
     add the tool to the plan they already pay for.
   - The welcome email's portal link opens Stripe's portal, where you can
     cancel; the tools come off once Stripe ends the subscription.

5. To try tier prices, add them to `.dev-data/billing-config.json` (it's
   git-ignored) and restart:

   ```
   "tiers": {"2": {"month_cents": ..., "year_cents": ...}, "3": {...}}
   ```

The `dev_` prices, test customers and subscriptions stay in the sandbox; they
never reach live mode. Archive them in the Dashboard if they get in the way.

## Going live

1. Put live keys in all three places (the SSM parameter and both
   `STRIPE_API_KEY` secrets).
2. Set `stripe_mode = "live"` in `TFVARS_BILLING`.
3. Apply. The sandbox's products and webhook don't exist in live mode, so
   Terraform makes new ones; the lambda picks up the new price IDs and
   signing secret from the same apply.

Requests made while in test mode keep their test customer and subscription
IDs; clear the requests table (or leave those rows be) before inviting real
people.

## Tests

```sh
pip install boto3 -r requirements.txt
python -m unittest discover -p 'test_*.py'
```

They use fakes for DynamoDB, Stripe and SES, and sign webhook events with a
real Stripe signature.
