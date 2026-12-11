# One-time adoption into the S3 state (#179): Terraform Cloud was down, so
# instead of copying its state, every existing resource is imported. IDs come
# from names and data sources; nothing account-specific is written here.
# The custom MAIL FROM records and DMARC (lottery two-part, #180) were never
# applied, so they're created, not imported.
# Delete this file and .first-apply once that apply has run.

data "aws_sesv2_email_identity" "import" {
  email_identity = var.domain
}

locals {
  imp_zone   = data.aws_route53_zone.site.zone_id
  imp_tokens = data.aws_sesv2_email_identity.import.dkim_signing_attributes[0].tokens
}

import {
  to = aws_s3_bucket.data
  id = "setsunaya-daily-numbers"
}
import {
  to = aws_s3_bucket_public_access_block.data
  id = "setsunaya-daily-numbers"
}
import {
  to = aws_s3_bucket_lifecycle_configuration.data
  id = "setsunaya-daily-numbers"
}

# SES domain identity and its DNS
import {
  to = aws_sesv2_email_identity.domain
  id = var.domain
}
import {
  for_each = { for i in range(3) : tostring(i) => i }
  to       = aws_route53_record.dkim[each.value]
  id       = "${local.imp_zone}_${local.imp_tokens[each.value]}._domainkey.${var.domain}_CNAME"
}
import {
  to = aws_sesv2_email_identity_mail_from_attributes.domain
  id = var.domain
}

# Lambda and its schedule
import {
  to = aws_iam_role.daily
  id = "daily_numbers_lambda_role"
}
import {
  to = aws_iam_role_policy.daily
  id = "daily_numbers_lambda_role:daily_numbers_lambda_policy"
}
import {
  to = aws_cloudwatch_log_group.daily
  id = "/aws/lambda/daily_numbers"
}
import {
  to = aws_lambda_function.daily
  id = "daily_numbers"
}
import {
  to = aws_lambda_function_event_invoke_config.daily
  id = "daily_numbers"
}
import {
  to = aws_iam_role.scheduler
  id = "daily_numbers_scheduler_role"
}
import {
  to = aws_iam_role_policy.scheduler
  id = "daily_numbers_scheduler_role:daily_numbers_scheduler_policy"
}
import {
  to = aws_scheduler_schedule.daily
  id = "default/daily-numbers"
}
