# One-time takeover of the domain's sending setup from infra/lottery
# (December 2026), which lets go of it with `removed` blocks. Nothing is
# created or deleted in AWS. Delete this file once the apply has run.

data "aws_sesv2_email_identity" "existing" {
  email_identity = var.domain
}

locals {
  zone        = data.aws_route53_zone.site.zone_id
  dkim_tokens = data.aws_sesv2_email_identity.existing.dkim_signing_attributes[0].tokens
}

import {
  to = aws_sesv2_email_identity.domain
  id = var.domain
}

import {
  for_each = { for i in range(3) : tostring(i) => local.dkim_tokens[i] }
  to       = aws_route53_record.dkim[tonumber(each.key)]
  id       = "${local.zone}_${each.value}._domainkey.${var.domain}_CNAME"
}

import {
  to = aws_sesv2_email_identity_mail_from_attributes.domain
  id = var.domain
}

import {
  to = aws_route53_record.mail_from_mx
  id = "${local.zone}_mail.${var.domain}_MX"
}

import {
  to = aws_route53_record.mail_from_spf
  id = "${local.zone}_mail.${var.domain}_TXT"
}

import {
  to = aws_route53_record.dmarc
  id = "${local.zone}__dmarc.${var.domain}_TXT"
}
