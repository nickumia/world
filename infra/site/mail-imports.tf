# One-time takeover of the mail resources from the old infra/mail stack
# (December 2026). The resources already exist; these blocks only add them to
# site.tfstate, so nothing is created, replaced or deleted in AWS. The old
# mail.tfstate is no longer applied by CI (its folder is gone) and is deleted
# by hand after this applies (MAIL.md). Delete this file once the apply has run.
# Imports use the provider that the resource block names (aws.mail).

data "aws_sesv2_email_identity" "existing" {
  email_identity = local.mail_domain
}

locals {
  mail_dkim_tokens = data.aws_sesv2_email_identity.existing.dkim_signing_attributes[0].tokens
}

# --- DNS and sending ---------------------------------------------------------

import {
  to = aws_route53_record.mx
  id = "${local.mail_zone}_${local.mail_domain}_MX"
}

import {
  to = aws_sesv2_email_identity.domain
  id = local.mail_domain
}

import {
  to = aws_route53_record.dkim[0]
  id = "${local.mail_zone}_${local.mail_dkim_tokens[0]}._domainkey.${local.mail_domain}_CNAME"
}

import {
  to = aws_route53_record.dkim[1]
  id = "${local.mail_zone}_${local.mail_dkim_tokens[1]}._domainkey.${local.mail_domain}_CNAME"
}

import {
  to = aws_route53_record.dkim[2]
  id = "${local.mail_zone}_${local.mail_dkim_tokens[2]}._domainkey.${local.mail_domain}_CNAME"
}

import {
  to = aws_sesv2_email_identity_mail_from_attributes.domain
  id = local.mail_domain
}

import {
  to = aws_route53_record.mail_from_mx
  id = "${local.mail_zone}_mail.${local.mail_domain}_MX"
}

import {
  to = aws_route53_record.mail_from_spf
  id = "${local.mail_zone}_mail.${local.mail_domain}_TXT"
}

import {
  to = aws_route53_record.dmarc
  id = "${local.mail_zone}__dmarc.${local.mail_domain}_TXT"
}

# --- Storage -------------------------------------------------------------------

import {
  to = aws_s3_bucket.inbound
  id = "setsunaya-inbound-mail"
}

import {
  to = aws_s3_bucket_public_access_block.inbound
  id = "setsunaya-inbound-mail"
}

import {
  to = aws_s3_bucket_lifecycle_configuration.inbound
  id = "setsunaya-inbound-mail"
}

import {
  to = aws_s3_bucket_policy.inbound
  id = "setsunaya-inbound-mail"
}

# --- Lambda --------------------------------------------------------------------

import {
  to = aws_iam_role.forward
  id = "mail_forward_lambda_role"
}

import {
  to = aws_iam_role_policy.forward
  id = "mail_forward_lambda_role:mail_forward_lambda_policy"
}

import {
  to = aws_cloudwatch_log_group.forward
  id = "/aws/lambda/mail_forward"
}

import {
  to = aws_lambda_function.forward
  id = "mail_forward"
}

import {
  to = aws_lambda_permission.ses
  id = "mail_forward/AllowSESInvoke"
}

# --- Receiving -----------------------------------------------------------------

import {
  to = aws_ses_receipt_rule_set.inbound
  id = local.mail_rule_set
}

import {
  to = aws_ses_active_receipt_rule_set.inbound
  id = local.mail_rule_set
}

import {
  to = aws_ses_receipt_rule.forward
  id = "${local.mail_rule_set}:${local.mail_rule}"
}
