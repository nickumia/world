# Email sign-ups for talks (setsunaya.com/talk?t=<slug>), managed from the
# private /talks tool. See README.md. Nothing here can reach the lifegrowth
# data bucket: separate role, separate state. It does read the tools' invite
# list (life-tracker-users), to let invited members host talks (#229).

# The tools' invite table, owned by the lifegrowth stack; looked up by name.
data "aws_dynamodb_table" "users" {
  name = var.users_table_name
}

data "aws_caller_identity" "current" {}

locals {
  session_secret_arn = "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/${trimprefix(var.session_secret_parameter, "/")}"
}

# ------------------------------------------------------------------ storage
# On-demand billing: no charge while idle. Encryption at rest uses DynamoDB's
# AWS-owned key, which is free. server_side_encryption enabled = true would
# switch to the AWS-managed KMS key, which bills KMS requests. It has to say
# false: removing the block keeps whatever key is already in place.
# PITR is billed on table size (cents per GB); these tables hold kilobytes.

resource "aws_dynamodb_table" "talks" {
  name         = "email-query-talks"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "slug"

  attribute {
    name = "slug"
    type = "S"
  }

  # false = the AWS-owned key, not "unencrypted" (see note above).
  server_side_encryption {
    enabled = false
  }

  point_in_time_recovery {
    enabled = true
  }

  # Hosts' talks and sign-up lists: AWS refuses to delete the table while
  # this is on, and Terraform refuses to plan a delete or a replacement.
  # Closing a talk deletes its items, never the table.
  deletion_protection_enabled = true

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_dynamodb_table" "signups" {
  name         = "email-query-signups"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "talk"
  range_key    = "email"

  attribute {
    name = "talk"
    type = "S"
  }

  attribute {
    name = "email"
    type = "S"
  }

  # false = the AWS-owned key, not "unencrypted" (see note above).
  server_side_encryption {
    enabled = false
  }

  point_in_time_recovery {
    enabled = true
  }

  # Hosts' talks and sign-up lists: AWS refuses to delete the table while
  # this is on, and Terraform refuses to plan a delete or a replacement.
  # Closing a talk deletes its items, never the table.
  deletion_protection_enabled = true

  lifecycle {
    prevent_destroy = true
  }
}

# A host's own logo for a talk's form (optional), one small picture each.
# Apart from the talks, since every sign-up rewrites the talk's item.
resource "aws_dynamodb_table" "logos" {
  name         = "setsuna-talk-logos"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "slug"

  attribute {
    name = "slug"
    type = "S"
  }

  # false = the AWS-owned key, not "unencrypted" (see note above).
  server_side_encryption {
    enabled = false
  }

  point_in_time_recovery {
    enabled = true
  }

  deletion_protection_enabled = true

  lifecycle {
    prevent_destroy = true
  }
}

# Signs the form tickets (see email_query.py). Lives in the workspace state.
resource "random_password" "ticket_secret" {
  length  = 48
  special = false
}

# In Parameter Store, not the lambda's settings, which anyone who may look at
# the lambda can read. /setsuna/generated/ is for secrets Terraform makes
# (they're in its private, encrypted state too); CI's plan role may read only
# that folder (infra/bootstrap).
resource "aws_ssm_parameter" "ticket_secret" {
  name        = "/setsuna/generated/talks-ticket-secret"
  description = "Signs the talk form's tickets"
  type        = "SecureString" # under the free AWS-managed aws/ssm key
  value       = random_password.ticket_secret.result
}

# ------------------------------------------------------------------ lambda

resource "aws_iam_role" "email_query" {
  name = "email_query_lambda_role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "email_query" {
  name = "email_query_lambda_policy"
  role = aws_iam_role.email_query.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.email_query.arn}:*"
      },
      {
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem",
          "dynamodb:DeleteItem",
          "dynamodb:Query",
          "dynamodb:Scan",
          "dynamodb:BatchWriteItem",
          "dynamodb:ConditionCheckItem",
        ]
        Resource = [aws_dynamodb_table.talks.arn, aws_dynamodb_table.signups.arn, aws_dynamodb_table.logos.arn]
      },
      {
        # Who may host: read an invite, and bind the Google account ID on a
        # member's first sign-in (a conditional write, as the tools do).
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = data.aws_dynamodb_table.users.arn
      },
      {
        # The tools' session secret and the ticket secret (each a SecureString under the AWS-managed
        # aws/ssm key, which already lets this account decrypt through SSM).
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = [local.session_secret_arn, aws_ssm_parameter.ticket_secret.arn]
      },
    ]
  })
}

# Created here (not by the lambda) so logs expire. Emails are never logged.
resource "aws_cloudwatch_log_group" "email_query" {
  name              = "/aws/lambda/email_query_api"
  retention_in_days = 30
}

data "archive_file" "email_query" {
  type        = "zip"
  source_file = "${path.module}/email_query.py"
  output_path = "${path.module}/email_query.zip"
}

# PyJWT + cryptography for checking Google sign-in on /talks (#189), from
# requirements.txt. build_layer.sh fills build/layer first (CI runs it before
# every plan); without it the plan fails here. Same pinned versions = same
# zip, so a new layer version is published only when requirements.lock changes.
data "archive_file" "deps" {
  type        = "zip"
  source_dir  = "${path.module}/build/layer"
  output_path = "${path.module}/email_query_deps.zip"
}

resource "aws_lambda_layer_version" "deps" {
  layer_name          = "setsuna-talks-deps"
  description         = "PyJWT + cryptography for the talks lambda (infra/email-query/requirements.txt)"
  filename            = data.archive_file.deps.output_path
  source_code_hash    = data.archive_file.deps.output_base64sha256
  compatible_runtimes = ["python3.12"]
}

resource "aws_lambda_function" "email_query" {
  function_name    = "email_query_api"
  role             = aws_iam_role.email_query.arn
  handler          = "email_query.lambda_handler"
  runtime          = "python3.12"
  timeout          = 15
  memory_size      = 512 # more memory is more CPU: cold starts took ~3 s at 256
  filename         = data.archive_file.email_query.output_path
  source_code_hash = data.archive_file.email_query.output_base64sha256
  layers           = [aws_lambda_layer_version.deps.arn]

  environment {
    variables = {
      TALKS_TABLE   = aws_dynamodb_table.talks.name
      SIGNUPS_TABLE = aws_dynamodb_table.signups.name
      LOGOS_TABLE   = aws_dynamodb_table.logos.name
      # A new version restarts the lambda, which reads the secret once.
      TICKET_SECRET_PARAM = aws_ssm_parameter.ticket_secret.name
      SECRETS_VERSION     = tostring(aws_ssm_parameter.ticket_secret.version)
      GOOGLE_CLIENT_ID    = var.google_client_id
      ALLOWED_EMAILS      = join(",", var.allowed_emails)
      USERS_TABLE         = data.aws_dynamodb_table.users.name
      # The tools' 30-day sign-in (infra/lifegrowth/README_TRACKER.md).
      SESSION_SECRET_PARAM = var.session_secret_parameter
    }
  }

  depends_on = [aws_cloudwatch_log_group.email_query, aws_iam_role_policy.email_query]
}

# ------------------------------------------------------------------ API
# HTTP API: CORS preflight and throttling are handled by API Gateway.

resource "aws_apigatewayv2_api" "email_query" {
  name          = "email-query"
  protocol_type = "HTTP"

  cors_configuration {
    allow_origins  = var.cors_origins
    allow_methods  = ["GET", "POST", "OPTIONS"]
    allow_headers  = ["content-type", "authorization"]
    expose_headers = ["x-setsuna-session"] # the tools' 30-day sign-in
    max_age        = 3600
  }
}

resource "aws_apigatewayv2_integration" "email_query" {
  api_id                 = aws_apigatewayv2_api.email_query.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.email_query.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "email_query" {
  for_each  = toset(["GET /signup", "POST /signup", "GET /talks", "POST /talks"])
  api_id    = aws_apigatewayv2_api.email_query.id
  route_key = each.key
  target    = "integrations/${aws_apigatewayv2_integration.email_query.id}"
}

resource "aws_apigatewayv2_stage" "email_query" {
  api_id      = aws_apigatewayv2_api.email_query.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = var.throttle_rate
    throttling_burst_limit = var.throttle_burst
  }

  # Anything that isn't a sign-up gets a much smaller share.
  dynamic "route_settings" {
    for_each = toset(["GET /talks", "POST /talks"])
    content {
      route_key              = route_settings.value
      throttling_rate_limit  = 2
      throttling_burst_limit = 10
    }
  }

  depends_on = [aws_apigatewayv2_route.email_query]
}

resource "aws_lambda_permission" "email_query" {
  statement_id  = "AllowExecutionFromAPIGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.email_query.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.email_query.execution_arn}/*/*"
}
