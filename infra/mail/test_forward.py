import unittest
from email import message_from_bytes, policy

from forward import rewrite

SENDER = "hello@setsunaya.com"

RAW = (
    b"Return-Path: <bounce@example.org>\r\n"
    b"DKIM-Signature: v=1; a=rsa-sha256; d=example.org; b=abc\r\n"
    b"Message-ID: <123@example.org>\r\n"
    b"From: Ada Lovelace <ada@example.org>\r\n"
    b"To: hello@setsunaya.com\r\n"
    b"Subject: Hello there\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n"
    b"\r\n"
    b"Body text.\r\n"
)


def parse(raw):
    return message_from_bytes(raw, policy=policy.SMTP)


class RewriteTest(unittest.TestCase):
    def test_from_is_ours_and_reply_goes_to_sender(self):
        out = parse(rewrite(RAW, SENDER))
        self.assertEqual(out["From"].addresses[0].addr_spec, SENDER)
        self.assertEqual(out["From"].addresses[0].display_name, "Ada Lovelace via Setsuna")
        self.assertEqual(out["Reply-To"].addresses[0].addr_spec, "ada@example.org")

    def test_drops_original_delivery_headers(self):
        out = parse(rewrite(RAW, SENDER))
        for header in ("DKIM-Signature", "Return-Path", "Message-ID"):
            self.assertIsNone(out[header], header)

    def test_keeps_subject_recipients_and_body(self):
        out = parse(rewrite(RAW, SENDER))
        self.assertEqual(out["Subject"], "Hello there")
        self.assertEqual(out["To"], "hello@setsunaya.com")
        self.assertEqual(out.get_content().strip(), "Body text.")

    def test_keeps_an_existing_reply_to(self):
        raw = RAW.replace(b"Subject:", b"Reply-To: team@example.org\r\nSubject:")
        out = parse(rewrite(raw, SENDER))
        self.assertEqual(out["Reply-To"].addresses[0].addr_spec, "team@example.org")
        self.assertEqual(len(out.get_all("Reply-To")), 1)

    def test_bare_address_sender(self):
        raw = RAW.replace(b"From: Ada Lovelace <ada@example.org>", b"From: ada@example.org")
        out = parse(rewrite(raw, SENDER))
        self.assertEqual(out["From"].addresses[0].display_name, "ada@example.org via Setsuna")


if __name__ == "__main__":
    unittest.main()
