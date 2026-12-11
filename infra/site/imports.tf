# Adopt everything this stack manages into the S3 state (#179). Phase 1 of
# MIGRATION.md imported the first six resources into Terraform Cloud; that
# outage made the S3 move an import of all of it instead of a state copy.
# The plan must show imports only, plus aws_acm_certificate_validation,
# which can't be imported and is "created" without changing anything (it
# only waits for the certificate, which is already issued).
# Delete this file and .first-apply once that apply has run.
# Once imported, deleting a resource's code destroys it. To stop managing
# one, use a `removed` block with `lifecycle { destroy = false }`.

# The setsunaya.com certificate from Phase 2 (var.certificate_arn is the old
# kamutiv.com one, which Phase 2 replaced).
data "aws_acm_certificate" "import" {
  domain      = local.primary
  statuses    = ["ISSUED"]
  most_recent = true
}

import {
  to = aws_route53_zone.kamutiv
  id = var.kamutiv_zone_id
}

import {
  to = aws_route53_zone.setsunaya
  id = var.setsunaya_zone_id
}

import {
  to = aws_acm_certificate.site
  id = data.aws_acm_certificate.import.arn
}

import {
  to = aws_cloudfront_distribution.site
  id = var.distribution_id
}

import {
  to = aws_cloudfront_function.redirect
  id = "to-setsunaya"
}

# Record IDs are <zone id>_<name>_<type>.
import {
  for_each = local.kamutiv_records
  to       = aws_route53_record.kamutiv[each.key]
  id       = "${var.kamutiv_zone_id}_${each.value.name}_${each.value.type}"
}

import {
  for_each = toset(["setsunaya.com_A", "setsunaya.com_AAAA", "www.setsunaya.com_A", "www.setsunaya.com_AAAA"])
  to       = aws_route53_record.setsunaya[each.key]
  id       = "${var.setsunaya_zone_id}_${each.key}"
}

import {
  to = aws_route53_record.setsunaya_txt
  id = "${var.setsunaya_zone_id}_setsunaya.com_TXT"
}

# Certificate validation records: public DNS names, no account data.
import {
  for_each = {
    "setsunaya.com"       = "${var.setsunaya_zone_id}__510d86452aec910a31d1e35a6c60bba7.setsunaya.com"
    "www.setsunaya.com"   = "${var.setsunaya_zone_id}__855716f8b06d6cf58a57714bd2ccc9a7.www.setsunaya.com"
    "kamutiv.com"         = "${var.kamutiv_zone_id}__ac653eb1bff3ce3155bbc14a959496ef.kamutiv.com"
    "www.kamutiv.com"     = "${var.kamutiv_zone_id}__6654876a1617dcb55719cb704b24881b.www.kamutiv.com"
    "offline.kamutiv.com" = "${var.kamutiv_zone_id}__e9511652dd3363d475604429610817bd.offline.kamutiv.com"
  }
  to = aws_route53_record.cert_validation[each.key]
  id = "${each.value}_CNAME"
}
