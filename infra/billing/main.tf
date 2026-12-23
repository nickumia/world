# Paid access to the tools (#232): the request form, the owner's requests
# page, payment links, the Stripe webhook and a daily sweep, all in one
# lambda. See README.md. It writes to the tools' invite table
# (life-tracker-users) only to add or remove a paid tool.

data "aws_caller_identity" "current" {}

# The tools' invite table, owned by the lifegrowth stack; looked up by name.
data "aws_dynamodb_table" "users" {
  name = var.users_table_name
}

# ------------------------------------------------------------------ storage
# Same settings as the other stacks' tables: on demand, the free AWS-owned
# key (enabled = false means that key, not "unencrypted"), PITR on.

resource "aws_dynamodb_table" "requests" {
  name         = "setsuna-access-requests"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "id"

  attribute {
    name = "id"
    type = "S"
  }

  attribute {
    name = "email"
    type = "S"
  }

  # Earlier requests from the same person (repeat and blocked requests).
  global_secondary_index {
    name            = "email"
    projection_type = "ALL"

    key_schema {
      attribute_name = "email"
      key_type       = "HASH"
    }
  }

  server_side_encryption {
    enabled = false
  }

  point_in_time_recovery {
    enabled = true
  }

  deletion_protection_enabled = true
}

# Invite links and group codes (/codes, /invite): made on the requests
# page; each one opens one tool for the people it lets in.
resource "aws_dynamodb_table" "codes" {
  name         = "setsuna-access-codes"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "id"

  attribute {
    name = "id"
    type = "S"
  }

  server_side_encryption {
    enabled = false
  }

  point_in_time_recovery {
    enabled = true
  }

  deletion_protection_enabled = true
}

# Signs the form tickets and the links in emails (payment, portal).
resource "random_password" "ticket_secret" {
  length  = 48
  special = false
}

resource "random_password" "link_secret" {
  length  = 48
  special = false
}

# ------------------------------------------------------------------ lambda

locals {
  stripe_key_arn     = "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/${trimprefix(var.stripe_key_parameter, "/")}"
  session_secret_arn = "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/${trimprefix(var.session_secret_parameter, "/")}"
  tools_config = {
    for tool, name in var.tools : tool => {
      name        = name
      month       = stripe_price.tool["${tool}_month"].id
      year        = stripe_price.tool["${tool}_year"].id
      month_cents = var.monthly_price_cents
      year_cents  = var.yearly_price_cents
    }
  }
  tiers_config = {
    for n, v in var.tiers : n => {
      month       = stripe_price.tier["${n}_month"].id
      year        = stripe_price.tier["${n}_year"].id
      month_cents = v.month_cents
      year_cents  = v.year_cents
    }
  }

}

resource "aws_iam_role" "billing" {
  name = "setsuna_billing_lambda_role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "billing" {
  name = "setsuna_billing_lambda_policy"
  role = aws_iam_role.billing.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.billing.arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query", "dynamodb:Scan"]
        Resource = [aws_dynamodb_table.requests.arn, "${aws_dynamodb_table.requests.arn}/index/email"]
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Scan"]
        Resource = aws_dynamodb_table.codes.arn
      },
      {
        # Add or remove a paid tool on someone's invite, and list everyone
        # for the owner's People tab (Scan); nothing else there.
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Scan"]
        Resource = data.aws_dynamodb_table.users.arn
      },
      {
        # The Stripe key, a SecureString under the AWS-managed aws/ssm key
        # (whose key policy already lets this account decrypt through SSM).
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = local.stripe_key_arn
      },
      {
        # The tools' session secret (a SecureString under the AWS-managed
        # aws/ssm key, which already lets this account decrypt through SSM).
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = local.session_secret_arn
      },
      {
        Effect   = "Allow"
        Action   = "ses:SendEmail"
        Resource = "arn:aws:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}:identity/${var.mail_domain}"
        Condition = {
          StringEquals = { "ses:FromAddress" = var.mail_from }
        }
      },
    ]
  })
}

# Created here (not by the lambda) so logs expire. Emails are never logged.
resource "aws_cloudwatch_log_group" "billing" {
  name              = "/aws/lambda/setsuna_billing_api"
  retention_in_days = 30
}

data "archive_file" "billing" {
  type        = "zip"
  source_file = "${path.module}/billing.py"
  output_path = "${path.module}/billing.zip"
}

# stripe + PyJWT/cryptography from requirements.txt. build_layer.sh fills
# build/layer first (CI runs it before every plan).
data "archive_file" "deps" {
  type        = "zip"
  source_dir  = "${path.module}/build/layer"
  output_path = "${path.module}/billing_deps.zip"
}

resource "aws_lambda_layer_version" "deps" {
  layer_name          = "setsuna-billing-deps"
  description         = "stripe + PyJWT + cryptography for the billing lambda (infra/billing/requirements.txt)"
  filename            = data.archive_file.deps.output_path
  source_code_hash    = data.archive_file.deps.output_base64sha256
  compatible_runtimes = ["python3.12"]
}

resource "aws_lambda_function" "billing" {
  function_name    = "setsuna_billing_api"
  role             = aws_iam_role.billing.arn
  handler          = "billing.lambda_handler"
  runtime          = "python3.12"
  timeout          = 30
  memory_size      = 512 # more memory is more CPU: cold starts took ~3 s at 256
  filename         = data.archive_file.billing.output_path
  source_code_hash = data.archive_file.billing.output_base64sha256
  layers           = [aws_lambda_layer_version.deps.arn]

  environment {
    variables = {
      REQUESTS_TABLE   = aws_dynamodb_table.requests.name
      CODES_TABLE      = aws_dynamodb_table.codes.name
      USERS_TABLE      = data.aws_dynamodb_table.users.name
      TICKET_SECRET    = random_password.ticket_secret.result
      LINK_SECRET      = random_password.link_secret.result
      GOOGLE_CLIENT_ID = var.google_client_id
      ALLOWED_EMAILS   = join(",", var.allowed_emails)
      STRIPE_MODE      = var.stripe_mode
      STRIPE_KEY_PARAM = var.stripe_key_parameter
      # The tools' 30-day sign-in (infra/lifegrowth/README_TRACKER.md).
      SESSION_SECRET_PARAM = var.session_secret_parameter
      # Stripe gives the signing secret only when the endpoint is created;
      # Terraform keeps it in the (encrypted, private) state. A forged event
      # couldn't open anything anyway: the lambda re-reads every object from
      # Stripe with its own key before acting.
      STRIPE_WEBHOOK_SECRET = stripe_webhook_endpoint.billing.secret
      PORTAL_CONFIG         = stripe_billing_portal_configuration.billing.id
      API_URL               = aws_apigatewayv2_api.billing.api_endpoint
      SITE_URL              = var.site_url
      MAIL_FROM             = "Setsuna <${var.mail_from}>"
      REPLY_TO              = "hello@${var.mail_domain}"
      OWNER_NOTIFY          = var.owner_notify
      PAY_LINK_DAYS         = tostring(var.pay_link_days)
      REMINDER_DAYS         = tostring(var.reminder_days)
      INVITE_LINK_DAYS      = tostring(var.invite_link_days)
      TOOLS                 = jsonencode(local.tools_config)
      TIERS                 = jsonencode(local.tiers_config)
      CLOSED_TOOLS          = jsonencode(var.closed_tools)
      REASONS               = jsonencode(var.reasons)
    }
  }

  depends_on = [aws_cloudwatch_log_group.billing]
}

# ------------------------------------------------------------------ API
# HTTP API: CORS preflight and throttling are handled by API Gateway.

resource "aws_apigatewayv2_api" "billing" {
  name          = "setsuna-billing"
  protocol_type = "HTTP"

  cors_configuration {
    allow_origins  = var.cors_origins
    allow_methods  = ["GET", "POST", "OPTIONS"]
    allow_headers  = ["content-type", "authorization"]
    expose_headers = ["x-setsuna-session"] # the tools' 30-day sign-in
    max_age        = 3600
  }
}

resource "aws_apigatewayv2_integration" "billing" {
  api_id                 = aws_apigatewayv2_api.billing.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.billing.invoke_arn
  payload_format_version = "2.0"
}

locals {
  routes = ["GET /request", "POST /request", "GET /requests", "POST /requests", "GET /offer", "POST /checkout", "GET /portal", "GET /plan", "POST /plan", "GET /my-plan", "POST /stripe/webhook", "GET /codes", "POST /codes", "GET /invite", "POST /invite"]
}

resource "aws_apigatewayv2_route" "billing" {
  for_each  = toset(local.routes)
  api_id    = aws_apigatewayv2_api.billing.id
  route_key = each.key
  target    = "integrations/${aws_apigatewayv2_integration.billing.id}"
}

resource "aws_apigatewayv2_stage" "billing" {
  api_id      = aws_apigatewayv2_api.billing.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = 5
    throttling_burst_limit = 20
  }

  # The public form gets a small share of its own.
  route_settings {
    route_key              = "POST /request"
    throttling_rate_limit  = 1
    throttling_burst_limit = 5
  }

  # Invite links and codes: kept small too, so nobody can try codes quickly,
  # with room for a group opening one link at about the same time.
  route_settings {
    route_key              = "GET /invite"
    throttling_rate_limit  = 2
    throttling_burst_limit = 10
  }

  route_settings {
    route_key              = "POST /invite"
    throttling_rate_limit  = 2
    throttling_burst_limit = 10
  }

  depends_on = [aws_apigatewayv2_route.billing]
}

resource "aws_lambda_permission" "api" {
  statement_id  = "AllowExecutionFromAPIGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.billing.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.billing.execution_arn}/*/*"
}

# ------------------------------------------------------------------ daily sweep
# One reminder for unpaid invites, then expiry. EventBridge rules are free.

resource "aws_cloudwatch_event_rule" "sweep" {
  name                = "setsuna-billing-sweep"
  description         = "Reminders and expiry for unpaid tool invites (infra/billing)"
  schedule_expression = "cron(0 14 * * ? *)" # 9 AM New York (10 AM in summer)
}

resource "aws_cloudwatch_event_target" "sweep" {
  rule  = aws_cloudwatch_event_rule.sweep.name
  arn   = aws_lambda_function.billing.arn
  input = jsonencode({ sweep = true })
}

resource "aws_lambda_permission" "sweep" {
  statement_id  = "AllowExecutionFromEventBridge"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.billing.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.sweep.arn
}
