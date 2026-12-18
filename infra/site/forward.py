"""Forward mail sent to hello@setsunaya.com (and any other alias) to a private inbox.

SES receives the message, saves it to the bucket under inbound/<messageId>,
then invokes this function. The function reads the saved message, rewrites
the headers so SES can send it on from our own domain, and sends it to
FORWARD_TO.

Why rewrite: SES only sends From addresses we own, so the forwarded mail is
From "<original sender> via Setsuna" <hello@setsunaya.com>, with Reply-To set
to the original sender. Hitting Reply in Gmail answers the person who wrote.

Addresses are never logged; only SES's message ID is.
"""

import os
from email import message_from_bytes, policy
from email.utils import getaddresses, formataddr

# Headers that belong to the original delivery and would break or confuse
# the forward: the original signature no longer matches the rewritten
# headers, and SES sets its own Return-Path and Message-ID.
DROP_HEADERS = ("DKIM-Signature", "Return-Path", "Sender", "Message-ID", "Errors-To")


def rewrite(raw: bytes, sender: str, brand: str = "Setsuna") -> bytes:
    """Return the message ready for SES to send on from `sender`."""
    msg = message_from_bytes(raw, policy=policy.SMTP)

    original = getaddresses(msg.get_all("From", []))
    name, addr = original[0] if original else ("", "")
    shown = name or addr or "Someone"

    for header in DROP_HEADERS:
        del msg[header]

    if addr and not msg.get("Reply-To"):
        msg["Reply-To"] = formataddr((name, addr))
    del msg["From"]
    msg["From"] = formataddr((f"{shown} via {brand}", sender))
    return msg.as_bytes()


def lambda_handler(event, _context):
    import boto3  # imported here so the tests run without it

    record = event["Records"][0]["ses"]
    receipt = record["receipt"]
    message_id = record["mail"]["messageId"]

    # SES scans every message; don't pass on what it marks as spam or a virus.
    verdicts = {k: receipt.get(k, {}).get("status") for k in ("spamVerdict", "virusVerdict")}
    if "FAIL" in verdicts.values():
        print(f"dropped {message_id}: {verdicts}")
        return {"forwarded": False}

    bucket = os.environ["BUCKET"]
    prefix = os.environ.get("PREFIX", "inbound/")
    sender = os.environ["SENDER"]
    forward_to = os.environ["FORWARD_TO"]

    raw = boto3.client("s3").get_object(Bucket=bucket, Key=f"{prefix}{message_id}")["Body"].read()
    boto3.client("sesv2").send_email(
        FromEmailAddress=sender,
        Destination={"ToAddresses": [forward_to]},
        Content={"Raw": {"Data": rewrite(raw, sender)}},
    )
    print(f"forwarded {message_id}")
    return {"forwarded": True}
