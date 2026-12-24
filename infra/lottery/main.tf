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

# Read and written over HTTPS or not at all.
resource "aws_s3_bucket_policy" "data" {
  bucket = aws_s3_bucket.data.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "TLSOnly"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.data.arn, "${aws_s3_bucket.data.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })

  depends_on = [aws_s3_bucket_public_access_block.data]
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
# Sending as the domain (the SES domain identity, DKIM, MAIL FROM, DMARC) is
# set up in infra/site (mail.tf), which owns the domain's email. This stack only sends
# from numbers@. While the account is in the SES sandbox, every recipient
# must also be verified (AWS emails each one a link to click once). That
# happens outside Terraform; see the removed block below and README.md.

# These moved to infra/mail (December 2026), and from there to infra/site.
# `removed` with destroy = false let go of them without deleting anything.
removed {
  from = aws_sesv2_email_identity.domain
  lifecycle {
    destroy = false
  }
}

removed {
  from = aws_route53_record.dkim
  lifecycle {
    destroy = false
  }
}

removed {
  from = aws_sesv2_email_identity_mail_from_attributes.domain
  lifecycle {
    destroy = false
  }
}

removed {
  from = aws_route53_record.mail_from_mx
  lifecycle {
    destroy = false
  }
}

removed {
  from = aws_route53_record.mail_from_spf
  lifecycle {
    destroy = false
  }
}

removed {
  from = aws_route53_record.dmarc
  lifecycle {
    destroy = false
  }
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
