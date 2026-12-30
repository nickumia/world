
# Private bucket for the tracker data (it used to live in the public site bucket)
resource "aws_s3_bucket" "life_tracker_data" {
  bucket = var.data_bucket_name

  # Everyone's tool data: Terraform refuses to plan deleting or replacing it
  # (a renamed resource or bucket name would otherwise do that). Remove this
  # in a PR of its own if the bucket ever really has to go.
  lifecycle {
    prevent_destroy = true
  }

  tags = {
    Name        = "Life Tracker Data"
    Environment = var.environment
    Project     = "Life Tracker MVP"
  }
}

resource "aws_s3_bucket_public_access_block" "life_tracker_data" {
  bucket                  = aws_s3_bucket.life_tracker_data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "life_tracker_data" {
  bucket = aws_s3_bucket.life_tracker_data.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

# Refuses any request that isn't over HTTPS. The lambda already uses it; this
# makes it impossible to read or save anyone's data without it.
resource "aws_s3_bucket_policy" "life_tracker_data" {
  bucket = aws_s3_bucket.life_tracker_data.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "TLSOnly"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.life_tracker_data.arn, "${aws_s3_bucket.life_tracker_data.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })

  depends_on = [aws_s3_bucket_public_access_block.life_tracker_data]
}

resource "aws_s3_bucket_server_side_encryption_configuration" "life_tracker_data" {
  bucket = aws_s3_bucket.life_tracker_data.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
    # AWS's default for new buckets; without this, applies would unblock SSE-C.
    blocked_encryption_types = ["SSE-C"]
  }
}

# The lambda rewrites one JSON file on every save; versioning makes a bad
# write recoverable.
resource "aws_s3_bucket_versioning" "life_tracker_data" {
  bucket = aws_s3_bucket.life_tracker_data.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "life_tracker_data" {
  bucket = aws_s3_bucket.life_tracker_data.id
  rule {
    id     = "expire-old-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 90
    }
  }
  depends_on = [aws_s3_bucket_versioning.life_tracker_data]
}

# Lambda IAM Role and Policy
resource "aws_iam_role" "life_tracker_lambda_role" {
  name = "life_tracker_lambda_role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
      }
    ]
  })

  tags = {
    Name        = "Life Tracker Lambda Role"
    Environment = var.environment
    Project     = "Life Tracker MVP"
  }
}

data "aws_caller_identity" "current" {}

locals {
  session_secret_arn = "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter/${trimprefix(var.session_secret_parameter, "/")}"
}

resource "aws_iam_policy" "life_tracker_lambda_policy" {
  name        = "life_tracker_lambda_policy"
  description = "Policy for Life Tracker Lambda function"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents"
        ]
        Resource = "arn:aws:logs:*:*:*"
      },
      {
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject"
        ]
        Resource = "${aws_s3_bucket.life_tracker_data.arn}/*"
      },
      {
        # Lets a missing data file read as NoSuchKey instead of AccessDenied.
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.life_tracker_data.arn
      },
      {
        # The tools' session secret (a SecureString under the AWS-managed
        # aws/ssm key, which already lets this account decrypt through SSM).
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = local.session_secret_arn
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "life_tracker_lambda_policy_attachment" {
  role       = aws_iam_role.life_tracker_lambda_role.name
  policy_arn = aws_iam_policy.life_tracker_lambda_policy.arn
}

# Lambda Function
resource "aws_lambda_function" "life_tracker_lambda" {
  function_name = "life_tracker_api"
  role          = aws_iam_role.life_tracker_lambda_role.arn
  handler       = "lambda_function.lambda_handler"
  runtime       = "python3.15"
  timeout       = 30
  # CPU comes with memory: at 128 MB a cold start took ~0.5 s and each request
  # 0.45-0.8 s. Billing is memory x time, so the faster runs cost about the
  # same, and this stays far inside the free tier.
  memory_size = 512

  environment {
    variables = {
      S3_BUCKET_NAME   = aws_s3_bucket.life_tracker_data.bucket
      GOOGLE_CLIENT_ID = var.google_client_id
      OWNER_EMAILS     = join(",", var.allowed_emails)
      USERS_TABLE      = aws_dynamodb_table.users.name
      DEBUG            = "false"
      # The 30-day sign-in shared with the talks and billing lambdas.
      SESSION_SECRET_PARAM = var.session_secret_parameter
      # Each person's own share of the shared limit below (#196).
      PERSON_RATE  = tostring(var.person_rate)
      PERSON_BURST = tostring(var.person_burst)
      # Sites whose pages may read the answers.
      CORS_ORIGINS = join(",", var.cors_origins)
      # Archived life tracker: reads stay on, writes only when re-enabled.
      TRACKER_ACCEPTS_ENTRIES = var.tracker_accepts_entries ? "true" : "false"
    }
  }

  filename         = "lambda_function.zip"
  source_code_hash = data.archive_file.lambda_zip.output_base64sha256
  layers           = [aws_lambda_layer_version.deps.arn]

  tags = {
    Name        = "Life Tracker API Lambda"
    Environment = var.environment
    Project     = "Life Tracker MVP"
  }
}

# The lambda's logs: error types only, never request bodies or personal data,
# kept 30 days as the privacy page (/privacy#tools) says (#195). Lambda made
# this group on its first run with no expiry, hence the import.
import {
  to = aws_cloudwatch_log_group.life_tracker_lambda
  id = "/aws/lambda/life_tracker_api"
}

resource "aws_cloudwatch_log_group" "life_tracker_lambda" {
  name              = "/aws/lambda/${aws_lambda_function.life_tracker_lambda.function_name}"
  retention_in_days = 30

  tags = {
    Environment = var.environment
    Project     = "Life Tracker MVP"
  }
}

# Create zip file for Lambda
data "archive_file" "lambda_zip" {
  type        = "zip"
  source_file = "${path.module}/lambda_function.py"
  output_path = "${path.module}/lambda_function.zip"
}

# Its packages (requirements.txt: PyJWT + cryptography, for checking Google
# sign-in tokens locally, #189). build_layer.sh fills build/layer first; if
# it hasn't run, the plan fails here instead of shipping without them. The
# zip is byte-identical for the same pinned versions, so a new layer version
# is published only when requirements.lock changes.
data "archive_file" "deps_zip" {
  type        = "zip"
  source_dir  = "${path.module}/build/layer"
  output_path = "${path.module}/lambda_deps.zip"
}

resource "aws_lambda_layer_version" "deps" {
  layer_name          = "setsuna-tools-deps"
  description         = "PyJWT + cryptography for the tools lambda (infra/lifegrowth/requirements.txt)"
  filename            = data.archive_file.deps_zip.output_path
  source_code_hash    = data.archive_file.deps_zip.output_base64sha256
  compatible_runtimes = ["python3.15"]
}

# API Gateway
resource "aws_api_gateway_rest_api" "life_tracker_api" {
  name        = "Life Tracker API"
  description = "API Gateway for Life Tracker MVP"
  # gzip responses over 1 KB when the browser asks (they all do): the JSON
  # documents, check-off histories most of all, shrink to about a tenth.
  minimum_compression_size = "1024"

  tags = {
    Name        = "Life Tracker API Gateway"
    Environment = var.environment
    Project     = "Life Tracker MVP"
  }
}

resource "aws_api_gateway_resource" "life_tracker_resource" {
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  parent_id   = aws_api_gateway_rest_api.life_tracker_api.root_resource_id
  path_part   = "tracker"
}

locals {
  http_methods = ["GET", "POST", "OPTIONS"]
}

resource "aws_api_gateway_method" "life_tracker_method" {
  for_each      = toset(local.http_methods)
  rest_api_id   = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id   = aws_api_gateway_resource.life_tracker_resource.id
  http_method   = each.key
  authorization = "NONE"
}

resource "aws_api_gateway_integration" "life_tracker_integration" {
  for_each                = toset(["GET", "POST"])
  rest_api_id             = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id             = aws_api_gateway_resource.life_tracker_resource.id
  http_method             = aws_api_gateway_method.life_tracker_method[each.key].http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST" # AWS_PROXY always uses POST
  uri                     = aws_lambda_function.life_tracker_lambda.invoke_arn
}

# Integration responses for GET method (AWS_PROXY needs explicit responses)
resource "aws_api_gateway_integration_response" "life_tracker_get_integration_response" {
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id = aws_api_gateway_resource.life_tracker_resource.id
  http_method = aws_api_gateway_method.life_tracker_method["GET"].http_method
  status_code = "200"
  response_parameters = {
    "method.response.header.Access-Control-Allow-Headers" = "'Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent'"
    "method.response.header.Access-Control-Allow-Methods" = "'GET,POST,OPTIONS'"
    "method.response.header.Access-Control-Allow-Origin"  = "'*'"
  }
}

# Integration responses for POST method (AWS_PROXY needs explicit responses)
resource "aws_api_gateway_integration_response" "life_tracker_post_integration_response" {
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id = aws_api_gateway_resource.life_tracker_resource.id
  http_method = aws_api_gateway_method.life_tracker_method["POST"].http_method
  status_code = "200"
  response_parameters = {
    "method.response.header.Access-Control-Allow-Headers" = "'Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent'"
    "method.response.header.Access-Control-Allow-Methods" = "'GET,POST,OPTIONS'"
    "method.response.header.Access-Control-Allow-Origin"  = "'*'"
  }
}

# OPTIONS method for CORS (separate from Lambda integration)
resource "aws_api_gateway_integration" "life_tracker_options_integration" {
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id = aws_api_gateway_resource.life_tracker_resource.id
  http_method = aws_api_gateway_method.life_tracker_method["OPTIONS"].http_method
  type        = "MOCK"

  request_templates = {
    "application/json" = "{\"statusCode\": 200}"
  }

  # Ensure this is created after the OPTIONS method
  depends_on = [aws_api_gateway_method.life_tracker_method]
}

resource "aws_api_gateway_method_response" "life_tracker_options_method_response" {
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id = aws_api_gateway_resource.life_tracker_resource.id
  http_method = aws_api_gateway_method.life_tracker_method["OPTIONS"].http_method
  status_code = "200"

  response_parameters = {
    "method.response.header.Access-Control-Allow-Headers" = true
    "method.response.header.Access-Control-Allow-Methods" = true
    "method.response.header.Access-Control-Allow-Origin"  = true
    "method.response.header.Access-Control-Max-Age"       = true
  }
}

resource "aws_api_gateway_integration_response" "life_tracker_options_response" {
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id = aws_api_gateway_resource.life_tracker_resource.id
  http_method = aws_api_gateway_method.life_tracker_method["OPTIONS"].http_method
  status_code = "200"

  response_parameters = {
    "method.response.header.Access-Control-Allow-Headers" = "'Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent'"
    "method.response.header.Access-Control-Allow-Methods" = "'GET,POST,OPTIONS'"
    "method.response.header.Access-Control-Allow-Origin"  = "'*'"
    # Browsers keep this answer 2 hours (Chrome's cap), so each request
    # after the first skips the extra OPTIONS round trip before it.
    "method.response.header.Access-Control-Max-Age" = "'7200'"
  }

  # Ensure this is created after the method response
  depends_on = [aws_api_gateway_method_response.life_tracker_options_method_response]
}

# /nutrition: a second tool on the same lambda (routed by path inside it),
# so it shares the Google sign-in and the private data bucket.
resource "aws_api_gateway_resource" "nutrition" {
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  parent_id   = aws_api_gateway_rest_api.life_tracker_api.root_resource_id
  path_part   = "nutrition"
}

resource "aws_api_gateway_method" "nutrition" {
  for_each      = toset(local.http_methods)
  rest_api_id   = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id   = aws_api_gateway_resource.nutrition.id
  http_method   = each.key
  authorization = "NONE"
}

resource "aws_api_gateway_integration" "nutrition" {
  for_each                = toset(["GET", "POST"])
  rest_api_id             = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id             = aws_api_gateway_resource.nutrition.id
  http_method             = aws_api_gateway_method.nutrition[each.key].http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = aws_lambda_function.life_tracker_lambda.invoke_arn
}

resource "aws_api_gateway_integration" "nutrition_options" {
  rest_api_id       = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id       = aws_api_gateway_resource.nutrition.id
  http_method       = aws_api_gateway_method.nutrition["OPTIONS"].http_method
  type              = "MOCK"
  request_templates = { "application/json" = "{\"statusCode\": 200}" }
}

resource "aws_api_gateway_method_response" "nutrition_options" {
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id = aws_api_gateway_resource.nutrition.id
  http_method = aws_api_gateway_method.nutrition["OPTIONS"].http_method
  status_code = "200"
  response_parameters = {
    "method.response.header.Access-Control-Allow-Headers" = true
    "method.response.header.Access-Control-Allow-Methods" = true
    "method.response.header.Access-Control-Allow-Origin"  = true
    "method.response.header.Access-Control-Max-Age"       = true
  }
}

resource "aws_api_gateway_integration_response" "nutrition_options" {
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id = aws_api_gateway_resource.nutrition.id
  http_method = aws_api_gateway_method.nutrition["OPTIONS"].http_method
  status_code = "200"
  response_parameters = {
    "method.response.header.Access-Control-Allow-Headers" = "'Content-Type,Authorization'"
    "method.response.header.Access-Control-Allow-Methods" = "'GET,POST,OPTIONS'"
    "method.response.header.Access-Control-Allow-Origin"  = "'*'"
    # Browsers keep this answer 2 hours (Chrome's cap), so each request
    # after the first skips the extra OPTIONS round trip before it.
    "method.response.header.Access-Control-Max-Age" = "'7200'"
  }
  depends_on = [aws_api_gateway_method_response.nutrition_options, aws_api_gateway_integration.nutrition_options]
}

# More tools on the same lambda, one API path each (/checklist, ...), routed
# by path inside the lambda like /nutrition. Add a name to tool_paths for a
# new tool. (/nutrition predates this block and keeps its own resources.)
locals {
  tool_paths = ["checklist", "energy", "fitness"]
  tool_methods = {
    for pair in setproduct(local.tool_paths, local.http_methods) :
    "${pair[0]}/${pair[1]}" => { tool = pair[0], method = pair[1] }
  }
  tool_lambda_methods = { for k, v in local.tool_methods : k => v if v.method != "OPTIONS" }
}

resource "aws_api_gateway_resource" "tool" {
  for_each    = toset(local.tool_paths)
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  parent_id   = aws_api_gateway_rest_api.life_tracker_api.root_resource_id
  path_part   = each.key
}

resource "aws_api_gateway_method" "tool" {
  for_each      = local.tool_methods
  rest_api_id   = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id   = aws_api_gateway_resource.tool[each.value.tool].id
  http_method   = each.value.method
  authorization = "NONE"
}

resource "aws_api_gateway_integration" "tool" {
  for_each                = local.tool_lambda_methods
  rest_api_id             = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id             = aws_api_gateway_resource.tool[each.value.tool].id
  http_method             = aws_api_gateway_method.tool[each.key].http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = aws_lambda_function.life_tracker_lambda.invoke_arn
}

resource "aws_api_gateway_integration" "tool_options" {
  for_each          = toset(local.tool_paths)
  rest_api_id       = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id       = aws_api_gateway_resource.tool[each.key].id
  http_method       = aws_api_gateway_method.tool["${each.key}/OPTIONS"].http_method
  type              = "MOCK"
  request_templates = { "application/json" = "{\"statusCode\": 200}" }
}

resource "aws_api_gateway_method_response" "tool_options" {
  for_each    = toset(local.tool_paths)
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id = aws_api_gateway_resource.tool[each.key].id
  http_method = aws_api_gateway_method.tool["${each.key}/OPTIONS"].http_method
  status_code = "200"
  response_parameters = {
    "method.response.header.Access-Control-Allow-Headers" = true
    "method.response.header.Access-Control-Allow-Methods" = true
    "method.response.header.Access-Control-Allow-Origin"  = true
    "method.response.header.Access-Control-Max-Age"       = true
  }
}

resource "aws_api_gateway_integration_response" "tool_options" {
  for_each    = toset(local.tool_paths)
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  resource_id = aws_api_gateway_resource.tool[each.key].id
  http_method = aws_api_gateway_method.tool["${each.key}/OPTIONS"].http_method
  status_code = "200"
  response_parameters = {
    "method.response.header.Access-Control-Allow-Headers" = "'Content-Type,Authorization'"
    "method.response.header.Access-Control-Allow-Methods" = "'GET,POST,OPTIONS'"
    "method.response.header.Access-Control-Allow-Origin"  = "'*'"
    # Browsers keep this answer 2 hours (Chrome's cap), so each request
    # after the first skips the extra OPTIONS round trip before it.
    "method.response.header.Access-Control-Max-Age" = "'7200'"
  }
  depends_on = [aws_api_gateway_method_response.tool_options, aws_api_gateway_integration.tool_options]
}

resource "aws_api_gateway_deployment" "life_tracker_deployment" {
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id

  triggers = {
    redeployment = sha1(jsonencode([
      aws_api_gateway_rest_api.life_tracker_api.minimum_compression_size,
      aws_api_gateway_resource.life_tracker_resource.id,
      values(aws_api_gateway_method.life_tracker_method)[*].id,
      values(aws_api_gateway_integration.life_tracker_integration)[*].id,
      aws_api_gateway_integration_response.life_tracker_get_integration_response.id,
      aws_api_gateway_integration_response.life_tracker_post_integration_response.id,
      aws_api_gateway_integration.life_tracker_options_integration.id,
      aws_api_gateway_method_response.life_tracker_options_method_response.id,
      aws_api_gateway_integration_response.life_tracker_options_response.id,
      aws_lambda_permission.life_tracker_api_permission.id,
      aws_api_gateway_resource.nutrition.id,
      values(aws_api_gateway_method.nutrition)[*].id,
      values(aws_api_gateway_integration.nutrition)[*].id,
      aws_api_gateway_integration.nutrition_options.id,
      aws_api_gateway_method_response.nutrition_options.id,
      aws_api_gateway_integration_response.nutrition_options.id,
      values(aws_api_gateway_resource.tool)[*].id,
      values(aws_api_gateway_method.tool)[*].id,
      values(aws_api_gateway_integration.tool)[*].id,
      values(aws_api_gateway_integration.tool_options)[*].id,
      values(aws_api_gateway_method_response.tool_options)[*].id,
      values(aws_api_gateway_integration_response.tool_options)[*].id,
      # Changing a header on a response keeps its id, so the headers
      # themselves are here too, or the change never reaches the stage.
      aws_api_gateway_integration_response.life_tracker_options_response.response_parameters,
      aws_api_gateway_integration_response.nutrition_options.response_parameters,
      values(aws_api_gateway_integration_response.tool_options)[*].response_parameters,
    ]))
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_api_gateway_stage" "life_tracker_stage" {
  deployment_id = aws_api_gateway_deployment.life_tracker_deployment.id
  rest_api_id   = aws_api_gateway_rest_api.life_tracker_api.id
  stage_name    = var.environment

  # Enable CORS
  xray_tracing_enabled = false

  # CORS configuration
  variables = {
    enableCors     = true
    allowedOrigins = "*"
    allowedHeaders = "Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent"
    allowedMethods = "GET,POST,OPTIONS"
  }

  tags = {
    Name        = "Life Tracker API Stage"
    Environment = var.environment
    Project     = "Life Tracker MVP"
  }
}

# Rate limit for every method on the stage. Without this the API sits on
# the account default (10,000 req/s), and each request runs the lambda even
# when sign-in then refuses it. One person's tools need a handful of
# requests at a time (analytics sends 3 at once). This limit is shared by
# everyone; the lambda also gives each person their own smaller budget
# (person_rate, person_burst) and the pages back off when told to (#196).
resource "aws_api_gateway_method_settings" "life_tracker_throttle" {
  rest_api_id = aws_api_gateway_rest_api.life_tracker_api.id
  stage_name  = aws_api_gateway_stage.life_tracker_stage.stage_name
  method_path = "*/*"

  settings {
    throttling_rate_limit  = var.throttle_rate
    throttling_burst_limit = var.throttle_burst
  }
}

# Lambda permission for API Gateway
resource "aws_lambda_permission" "life_tracker_api_permission" {
  statement_id  = "AllowExecutionFromAPIGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.life_tracker_lambda.function_name
  principal     = "apigateway.amazonaws.com"

  source_arn = "${aws_api_gateway_rest_api.life_tracker_api.execution_arn}/*"
}