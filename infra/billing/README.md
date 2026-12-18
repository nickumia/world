# billing: tool access requests and Stripe

Invite-only, approve-first access to the tools (#232). Each tool is its own
subscription, monthly or yearly, and people mix and match.

```
/request form ──> pending ──(owner approves on /requests)──> approved
                                                               │ email: two pay links per tool
                                     one reminder, then lapse  │ (monthly, yearly)
                                                               v
                     Stripe Checkout (hosted) ──webhook──> active: tool added to the invite
                                                               │
             subscription ends (cancelled in the portal) ──────┤──> that tool comes off
             owner revokes on /requests ───────────────────────┘──> cancel + prorated refund
```

| Route | Who | What |
|---|---|---|
| `GET/POST /request` | anyone | the form's tools and reasons; send a request (signed ticket, honeypot, throttled) |
| `GET/POST /requests` | owners (Google sign-in, `allowed_emails`) | list requests; `approve`, `deny`, `revoke`, `resend` |
| `GET /pay` | link in the approval email | makes (or reuses) a Checkout Session for one tool and plan, then redirects to Stripe |
| `GET /portal` | link in the welcome email | Stripe's customer portal: card, invoices, cancel at period end |
| `POST /stripe/webhook` | Stripe | checks the signature, then re-reads the session or subscription from Stripe before acting |
| scheduled, daily | EventBridge | sends the one reminder, then lapses unpaid approvals |

Emails go through SES from `invites@setsunaya.com`, with replies to
`hello@setsunaya.com`: got your request, approved (pay links), reminder,
decline, welcome (portal link), revoked (refund amount). The owner gets a
short "new tool request" note.

Refunds on revoke: a monthly subscription gets its current month back in
full; a yearly one gets back the months not yet started, counting the month
in progress as unused. Someone who cancels in the portal keeps the tool to
the end of the period they paid for, with no refund.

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

## Setting it up

All in the Stripe sandbox first (`stripe_mode = "test"`, the default).

1. **The lambda's Stripe key**, in AWS Systems Manager → Parameter Store →
   Create parameter: name `/setsuna/billing/stripe-secret-key`, type
   SecureString, value a restricted key. Make the key in the Stripe Dashboard
   → Developers → API keys → Create restricted key, with:
   - Write: Checkout Sessions, Customers, Subscriptions, Refunds, Customer portal
   - Read: Invoices, Prices, Products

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
card `4242 4242 4242 4242`: request, approve, pay monthly and yearly, cancel
in the portal, revoke and check the refund, and let one link lapse.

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
