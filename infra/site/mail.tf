# Mail for the domain: hello@setsunaya.com (and any other alias) is received
# by SES, saved to a private bucket for 30 days, and forwarded by a small
# Lambda to a private inbox. See MAIL.md.
#
# It also owns sending as the domain (the SES domain identity, DKIM, MAIL
# FROM, DMARC), which every sender uses: these forwards and infra/lottery.
#
# This was its own stack (infra/mail, mail.tfstate) until December 2026. It
# moved here by import (#247); nothing was recreated. Its resources
# use the aws.mail provider (versions.tf) so they keep their own tags.

data "aws_caller_identity" "current" {}

locals {
  mail_domain     = local.primary
  mail_region     = "us-east-1" # same as the provider; SES receives mail here
  mail_zone       = aws_route53_zone.setsunaya.zone_id
  mail_account    = data.aws_caller_identity.current.account_id
  mail_recipients = [for a in var.aliases : "${a}@${local.mail_domain}"]
  mail_sender     = local.mail_recipients[0]
  mail_prefix     = "inbound/"
  mail_rule_set   = "setsunaya-inbound"
  mail_rule       = "forward"
  mail_rule_arn   = "arn:aws:ses:${local.mail_region}:${local.mail_account}:receipt-rule-set/${local.mail_rule_set}:receipt-rule/${local.mail_rule}"
}

# ------------------------------------------------------------------ DNS
# Mail for the bare domain goes to SES. No other MX exists for the apex
# (mail.<domain> has its own, for bounces, below).
resource "aws_route53_record" "mx" {
  provider = aws.mail

  zone_id = local.mail_zone
  name    = local.mail_domain
  type    = "MX"
  ttl     = 1800
  records = ["10 inbound-smtp.${local.mail_region}.amazonaws.com"]
}

# ------------------------------------------------------------------ sending
# The domain is verified with DKIM records in its Route 53 zone, so SES can
# send as any address @setsunaya.com.

resource "aws_sesv2_email_identity" "domain" {
  provider = aws.mail

  email_identity = local.mail_domain
}

resource "aws_route53_record" "dkim" {
  provider = aws.mail
  count    = 3

  zone_id = local.mail_zone
  name    = "${aws_sesv2_email_identity.domain.dkim_signing_attributes[0].tokens[count.index]}._domainkey.${local.mail_domain}"
  type    = "CNAME"
  ttl     = 1800
  records = ["${aws_sesv2_email_identity.domain.dkim_signing_attributes[0].tokens[count.index]}.dkim.amazonses.com"]
}

# Custom MAIL FROM: the bounce address becomes mail.<domain> instead of
# amazonses.com, so SPF lines up with the From domain and Gmail shows the
# mail as from setsunaya.com, not "via amazonses.com".
resource "aws_sesv2_email_identity_mail_from_attributes" "domain" {
  provider = aws.mail

  email_identity         = aws_sesv2_email_identity.domain.email_identity
  mail_from_domain       = "mail.${local.mail_domain}"
  behavior_on_mx_failure = "USE_DEFAULT_VALUE"
}

resource "aws_route53_record" "mail_from_mx" {
  provider = aws.mail

  zone_id = local.mail_zone
  name    = "mail.${local.mail_domain}"
  type    = "MX"
  ttl     = 1800
  records = ["10 feedback-smtp.${local.mail_region}.amazonses.com"]
}

resource "aws_route53_record" "mail_from_spf" {
  provider = aws.mail

  zone_id = local.mail_zone
  name    = "mail.${local.mail_domain}"
  type    = "TXT"
  ttl     = 1800
  records = ["v=spf1 include:amazonses.com ~all"]
}

# DMARC for the whole domain. p=quarantine: mail that claims to be from
# setsunaya.com but fails both DKIM and SPF (someone else's server pretending
# to be us) goes to spam. Everything we send goes through SES with this
# domain's DKIM, including the hello@ forwards (From is rewritten to
# hello@setsunaya.com), so our own mail passes. Anything new that sends as
# the domain must go through SES too, or it lands in spam. A DNS record is
# public, so dmarc_rua should be an address meant for reports.
resource "aws_route53_record" "dmarc" {
  provider = aws.mail

  zone_id = local.mail_zone
  name    = "_dmarc.${local.mail_domain}"
  type    = "TXT"
  ttl     = 1800
  records = [var.dmarc_rua == "" ? "v=DMARC1; p=quarantine" : "v=DMARC1; p=quarantine; rua=mailto:${var.dmarc_rua}"]
}

# ------------------------------------------------------------------ storage

resource "aws_s3_bucket" "inbound" {
  provider = aws.mail

  bucket = "setsunaya-inbound-mail"
}

resource "aws_s3_bucket_public_access_block" "inbound" {
  provider = aws.mail

  bucket                  = aws_s3_bucket.inbound.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Each message is kept only long enough to forward it and to look into a
# problem; the copy that matters is the one in the inbox.
resource "aws_s3_bucket_lifecycle_configuration" "inbound" {
  provider = aws.mail

  bucket = aws_s3_bucket.inbound.id

  rule {
    id     = "expire-inbound"
    status = "Enabled"
    filter {
      prefix = local.mail_prefix
    }
    expiration {
      days = 30
    }
  }
}

resource "aws_s3_bucket_policy" "inbound" {
  provider = aws.mail

  bucket = aws_s3_bucket.inbound.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "SESWritesInbound"
      Effect    = "Allow"
      Principal = { Service = "ses.amazonaws.com" }
      Action    = "s3:PutObject"
      Resource  = "${aws_s3_bucket.inbound.arn}/${local.mail_prefix}*"
      Condition = {
        StringEquals = { "AWS:SourceAccount" = local.mail_account }
        ArnLike      = { "AWS:SourceArn" = local.mail_rule_arn }
      }
      }, {
      # Forwarded mail is read and written over HTTPS or not at all.
      Sid       = "TLSOnly"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.inbound.arn, "${aws_s3_bucket.inbound.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

# ------------------------------------------------------------------ lambda

resource "aws_iam_role" "forward" {
  provider = aws.mail

  name = "mail_forward_lambda_role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "forward" {
  provider = aws.mail

  name = "mail_forward_lambda_policy"
  role = aws_iam_role.forward.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.forward.arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.inbound.arn}/${local.mail_prefix}*"
      },
      {
        # Raw sends: the forward keeps the original body and attachments.
        Effect   = "Allow"
        Action   = ["ses:SendEmail", "ses:SendRawEmail"]
        Resource = "arn:aws:ses:${local.mail_region}:${local.mail_account}:identity/*"
        Condition = {
          StringEquals = { "ses:FromAddress" = local.mail_sender }
        }
      },
    ]
  })
}

# Created here (not by the lambda) so logs expire. Addresses are never
# logged, only SES's message ID.
resource "aws_cloudwatch_log_group" "forward" {
  provider = aws.mail

  name              = "/aws/lambda/mail_forward"
  retention_in_days = 14
}

data "archive_file" "forward" {
  type        = "zip"
  output_path = "${path.module}/mail_forward.zip"

  source {
    content  = file("${path.module}/forward.py")
    filename = "forward.py"
  }
}

# A few hundred milliseconds per message; well inside the free tier.
resource "aws_lambda_function" "forward" {
  provider = aws.mail

  function_name    = "mail_forward"
  role             = aws_iam_role.forward.arn
  handler          = "forward.lambda_handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  timeout          = 30
  memory_size      = 256
  filename         = data.archive_file.forward.output_path
  source_code_hash = data.archive_file.forward.output_base64sha256

  environment {
    variables = {
      BUCKET     = aws_s3_bucket.inbound.bucket
      PREFIX     = local.mail_prefix
      SENDER     = local.mail_sender
      FORWARD_TO = var.forward_to
    }
  }

  depends_on = [aws_cloudwatch_log_group.forward]
}

resource "aws_lambda_permission" "ses" {
  provider = aws.mail

  statement_id   = "AllowSESInvoke"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.forward.function_name
  principal      = "ses.amazonaws.com"
  source_account = local.mail_account
  source_arn     = local.mail_rule_arn
}

# ------------------------------------------------------------------ receiving
# A region has one active receipt rule set per account. Nothing else in this
# account receives mail through SES, so this one is made active.

resource "aws_ses_receipt_rule_set" "inbound" {
  provider = aws.mail

  rule_set_name = local.mail_rule_set
}

resource "aws_ses_active_receipt_rule_set" "inbound" {
  provider = aws.mail

  rule_set_name = aws_ses_receipt_rule_set.inbound.rule_set_name
}

resource "aws_ses_receipt_rule" "forward" {
  provider = aws.mail

  name          = local.mail_rule
  rule_set_name = aws_ses_receipt_rule_set.inbound.rule_set_name
  recipients    = local.mail_recipients
  enabled       = true
  scan_enabled  = true
  tls_policy    = "Optional"

  s3_action {
    position          = 1
    bucket_name       = aws_s3_bucket.inbound.bucket
    object_key_prefix = local.mail_prefix
  }

  lambda_action {
    position        = 2
    function_arn    = aws_lambda_function.forward.arn
    invocation_type = "Event"
  }

  depends_on = [aws_s3_bucket_policy.inbound, aws_lambda_permission.ses]
}

output "mail_addresses" {
  value = local.mail_recipients
}

output "mail_bucket" {
  value = aws_s3_bucket.inbound.bucket
}
