# nickumia's Picks: a 5am ET email with NFL and lottery predictions, then results.
# See README.md. One Lambda run a day, a small private bucket, SES to send.

data "aws_caller_identity" "current" {}

locals {
  sender  = "numbers@${var.domain}"
  modules = ["daily.py", "sources.py", "lotto.py", "luck.py", "nfl.py", "layout.py"]
}

# ------------------------------------------------------------------ storage
# Draw history (so each run reads only new draws), saved NFL guesses and the
# season record, and a marker per sent day so a retry never sends twice.
# Well under 1 MB in total.

resource "aws_s3_bucket" "data" {
  bucket = "setsunaya-daily-numbers"
}

resource "aws_s3_bucket_public_access_block" "data" {
  bucket                  = aws_s3_bucket.data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "data" {
  bucket = aws_s3_bucket.data.id

  rule {
    id     = "expire-sent-markers"
    status = "Enabled"
    filter {
      prefix = "sent/"
    }
    expiration {
      days = 30
    }
  }
}

# ------------------------------------------------------------------ email (SES)
# The domain is verified with DKIM records in its Route 53 zone. While the
# account is in the SES sandbox, every recipient must also be verified (AWS
# emails each one a link to click once). That happens outside Terraform; see
# the removed block below and README.md.

data "aws_route53_zone" "site" {
  name = var.domain
}

resource "aws_sesv2_email_identity" "domain" {
  email_identity = var.domain
}

resource "aws_route53_record" "dkim" {
  count   = 3
  zone_id = data.aws_route53_zone.site.zone_id
  name    = "${aws_sesv2_email_identity.domain.dkim_signing_attributes[0].tokens[count.index]}._domainkey.${var.domain}"
  type    = "CNAME"
  ttl     = 1800
  records = ["${aws_sesv2_email_identity.domain.dkim_signing_attributes[0].tokens[count.index]}.dkim.amazonses.com"]
}

# Custom MAIL FROM: the bounce address becomes mail.<domain> instead of
# amazonses.com, so SPF lines up with the From domain and Gmail shows the
# mail as from setsunaya.com, not "via amazonses.com".
resource "aws_sesv2_email_identity_mail_from_attributes" "domain" {
  email_identity         = aws_sesv2_email_identity.domain.email_identity
  mail_from_domain       = "mail.${var.domain}"
  behavior_on_mx_failure = "USE_DEFAULT_VALUE"
}

resource "aws_route53_record" "mail_from_mx" {
  zone_id = data.aws_route53_zone.site.zone_id
  name    = "mail.${var.domain}"
  type    = "MX"
  ttl     = 1800
  records = ["10 feedback-smtp.${var.aws_region}.amazonses.com"]
}

resource "aws_route53_record" "mail_from_spf" {
  zone_id = data.aws_route53_zone.site.zone_id
  name    = "mail.${var.domain}"
  type    = "TXT"
  ttl     = 1800
  records = ["v=spf1 include:amazonses.com ~all"]
}

# DMARC for the whole domain. It lives here, not in infra/site (which owns
# the zone), because this stack is the only thing that sends mail from the
# domain; infra/site has no _dmarc record, so the two don't overlap. Move it
# there if anything else starts sending as setsunaya.com.
# p=quarantine: mail that claims to be from setsunaya.com but fails both
# DKIM and SPF (someone else's server pretending to be us) goes to spam.
# Everything we send is signed by SES's DKIM for this domain, including the
# hello@ forwards (infra/mail rewrites From to hello@setsunaya.com), so our
# own mail still passes. Anything new that sends as the domain must go
# through SES too, or it lands in spam. A DNS record is public, so dmarc_rua
# should be an address meant for reports, never a personal one.
resource "aws_route53_record" "dmarc" {
  zone_id = data.aws_route53_zone.site.zone_id
  name    = "_dmarc.${var.domain}"
  type    = "TXT"
  ttl     = 1800
  records = [var.dmarc_rua == "" ? "v=DMARC1; p=quarantine" : "v=DMARC1; p=quarantine; rua=mailto:${var.dmarc_rua}"]
}

# Recipients are never Terraform resources. An SES email identity's ID is the
# address itself, and Terraform prints resource IDs ("Creation complete
# [id=...]", "Refreshing state... [id=...]") in the CI log, which is public.
# `sensitive` hides a variable's value, not an ID built from it. This forgets
# the identities created by the first apply without deleting them in AWS, so
# a pending verification still works.
removed {
  from = aws_sesv2_email_identity.recipient

  lifecycle {
    destroy = false
  }
}

# ------------------------------------------------------------------ lambda

resource "aws_iam_role" "daily" {
  name = "daily_numbers_lambda_role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "daily" {
  name = "daily_numbers_lambda_policy"
  role = aws_iam_role.daily.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.daily.arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${aws_s3_bucket.data.arn}/*"
      },
      {
        # ListBucket only so a missing key reads as "not there" (404), not 403.
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.data.arn
      },
      {
        Effect   = "Allow"
        Action   = "ses:SendEmail"
        Resource = "arn:aws:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}:identity/*"
        Condition = {
          StringEquals = { "ses:FromAddress" = local.sender }
        }
      },
    ]
  })
}

# Created here (not by the lambda) so logs expire. Addresses are never logged
# (recipients appear as a short hash, recipient_key in daily.py).
resource "aws_cloudwatch_log_group" "daily" {
  name              = "/aws/lambda/daily_numbers"
  retention_in_days = 14
}

data "archive_file" "daily" {
  type        = "zip"
  output_path = "${path.module}/daily_numbers.zip"

  dynamic "source" {
    for_each = toset(local.modules)
    content {
      content  = file("${path.module}/${source.value}")
      filename = source.value
    }
  }
}

# Cost: one run a day of a few seconds (2-3 s with saved history, measured
# locally), mostly waiting on downloads. arm64 is the cheaper rate and 256 MB
# is plenty, since the work is network-bound. Well inside the free tier.
resource "aws_lambda_function" "daily" {
  function_name    = "daily_numbers"
  role             = aws_iam_role.daily.arn
  handler          = "daily.lambda_handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  timeout          = 120
  memory_size      = 256
  filename         = data.archive_file.daily.output_path
  source_code_hash = data.archive_file.daily.output_base64sha256

  environment {
    variables = {
      BUCKET      = aws_s3_bucket.data.bucket
      SENDER      = local.sender
      SENDER_NAME = var.sender_name
      RECIPIENTS  = join(",", var.recipients)
      # Where a reply goes. Sensitive, set by hand in TF Cloud; only here.
      REPLY_TO = var.reply_to
    }
  }

  depends_on = [aws_cloudwatch_log_group.daily]
}

# The scheduler invokes asynchronously; one Lambda retry is enough, and the
# sent/<date> marker stops a retry from sending a second email.
resource "aws_lambda_function_event_invoke_config" "daily" {
  function_name          = aws_lambda_function.daily.function_name
  maximum_retry_attempts = 1
}

# ------------------------------------------------------------------ schedule

resource "aws_iam_role" "scheduler" {
  name = "daily_numbers_scheduler_role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "scheduler.amazonaws.com" }
      Condition = {
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
      }
    }]
  })
}

resource "aws_iam_role_policy" "scheduler" {
  name = "daily_numbers_scheduler_policy"
  role = aws_iam_role.scheduler.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.daily.arn
    }]
  })
}

resource "aws_scheduler_schedule" "daily" {
  name                         = "daily-numbers"
  schedule_expression          = var.schedule
  schedule_expression_timezone = "America/New_York"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.daily.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = "{}"

    retry_policy {
      maximum_retry_attempts       = 2
      maximum_event_age_in_seconds = 3600
    }
  }
}
