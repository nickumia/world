# Phase 1 of MIGRATION.md: adopt what already exists. The first plan must
# show imports only (0 to add, 0 to change, 0 to destroy).
# Once imported, deleting a resource's code destroys it. To stop managing
# one, use a `removed` block with `lifecycle { destroy = false }`.

import {
  to = aws_route53_zone.kamutiv
  id = var.kamutiv_zone_id
}

import {
  to = aws_route53_zone.setsunaya
  id = var.setsunaya_zone_id
}

import {
  to = aws_route53domains_registered_domain.kamutiv
  id = "kamutiv.com"
}

import {
  to = aws_route53domains_registered_domain.setsunaya
  id = "setsunaya.com"
}

import {
  to = aws_acm_certificate.site
  id = var.certificate_arn
}

import {
  to = aws_cloudfront_distribution.site
  id = var.distribution_id
}

# kamutiv.com records that point at CloudFront (public DNS, 2026-12-08:
# A only, no AAAA; www.kamutiv.com has no record). Record IDs are
# <zone id>_<name>_<type>.
import {
  to = aws_route53_record.kamutiv["kamutiv.com_A"]
  id = "${var.kamutiv_zone_id}_kamutiv.com_A"
}

import {
  to = aws_route53_record.kamutiv["offline.kamutiv.com_A"]
  id = "${var.kamutiv_zone_id}_offline.kamutiv.com_A"
}
