# mail: hello@setsunaya.com

Mail sent to `hello@setsunaya.com` (and any other address in `aliases`)
arrives in a private inbox, at no real cost:

1. The domain's MX record points at SES, which receives the message, scans
   it for spam and viruses, and saves it to the private bucket
   `setsunaya-inbound-mail` under `inbound/` (kept 30 days).
2. SES then runs the `mail_forward` Lambda (`forward.py`). It drops anything
   SES marked as spam or a virus, and sends the rest to `forward_to` as
   **"&lt;original sender&gt; via Setsuna" &lt;hello@setsunaya.com&gt;**, with
   Reply-To set to the original sender, so Reply goes to the person who wrote.

Sending as the domain (DKIM, MAIL FROM, DMARC) is set up in `infra/lottery`;
this stack only adds receiving. `test_forward.py` checks the header rewrite
and runs in CI before each plan.

## Setting it up

1. Add the `TFVARS_MAIL` repository secret from `terraform.tfvars.example`
   (your inbox's address goes there, never in the repo).
2. Merge. CI applies the stack. (The first apply, December 2026, started
   without a state through a `.first-apply` file, deleted once it had run.)
3. **While the account is in the SES sandbox**, SES only sends to verified
   addresses, so verify `forward_to` once, by hand, as for the lottery
   recipients (`infra/lottery/README.md`, "After the first apply"). If it's
   already a verified lottery recipient, there's nothing to do.
4. Send a test to hello@setsunaya.com from another account.

## Replying as hello@setsunaya.com (optional, by hand)

Forwarding covers receiving. To also *send* as hello@ from Gmail, add it in
Gmail → Settings → Accounts → "Send mail as", with SES's SMTP server
(`email-smtp.us-east-1.amazonaws.com`, port 587, TLS) and SMTP credentials
from SES console → SMTP settings → "Create SMTP credentials". Those
credentials are an IAM access key, which CI's role can't create on purpose,
so this step stays manual. Keep them only in Gmail.

While the account is in the SES sandbox, SES only sends to verified
addresses, so replies to anyone else fail. Request production access first
(SES console → Account dashboard → "Request production access").

## Notes

- A region has one active receipt rule set per account. This stack makes
  `setsunaya-inbound` the active one; nothing else here receives mail.
- Addresses are never logged, only SES's message ID.
