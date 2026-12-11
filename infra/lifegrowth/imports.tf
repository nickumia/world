# One-time adoption into the S3 state (#179): Terraform Cloud was down, so
# instead of copying its state, every existing resource is imported. IDs are
# looked up by name (data sources below), so no account IDs are written here.
# The members table and its policy (#185) were never applied, so they're
# created, not imported. The first plan must show only imports, those two
# creations, and changes that were already waiting to be applied. Delete this file and .first-apply
# once that apply has run.

data "aws_caller_identity" "import" {}

data "aws_api_gateway_rest_api" "import" {
  name = "Life Tracker API"
}

data "aws_api_gateway_resource" "import" {
  for_each    = toset(concat(["tracker", "nutrition"], local.tool_paths))
  rest_api_id = data.aws_api_gateway_rest_api.import.id
  path        = "/${each.key}"
}

locals {
  imp_api    = data.aws_api_gateway_rest_api.import.id
  imp_path   = { for k, r in data.aws_api_gateway_resource.import : k => "${local.imp_api}/${r.id}" }
  imp_role   = "life_tracker_lambda_role"
  imp_policy = "arn:aws:iam::${data.aws_caller_identity.import.account_id}:policy/life_tracker_lambda_policy"
}

# ---------------------------------------------------------------- storage, IAM

import {
  to = aws_s3_bucket.life_tracker_data
  id = var.data_bucket_name
}
import {
  to = aws_s3_bucket_public_access_block.life_tracker_data
  id = var.data_bucket_name
}
import {
  to = aws_s3_bucket_ownership_controls.life_tracker_data
  id = var.data_bucket_name
}
import {
  to = aws_s3_bucket_server_side_encryption_configuration.life_tracker_data
  id = var.data_bucket_name
}
import {
  to = aws_s3_bucket_versioning.life_tracker_data
  id = var.data_bucket_name
}
import {
  to = aws_s3_bucket_lifecycle_configuration.life_tracker_data
  id = var.data_bucket_name
}
import {
  to = aws_iam_role.life_tracker_lambda_role
  id = local.imp_role
}
import {
  to = aws_iam_policy.life_tracker_lambda_policy
  id = local.imp_policy
}
import {
  to = aws_iam_role_policy_attachment.life_tracker_lambda_policy_attachment
  id = "${local.imp_role}/${local.imp_policy}"
}

# ---------------------------------------------------------------- lambda

import {
  to = aws_lambda_function.life_tracker_lambda
  id = "life_tracker_api"
}
import {
  to = aws_lambda_permission.life_tracker_api_permission
  id = "life_tracker_api/AllowExecutionFromAPIGateway"
}

# ---------------------------------------------------------------- API Gateway

import {
  to = aws_api_gateway_rest_api.life_tracker_api
  id = local.imp_api
}

# /tracker
import {
  to = aws_api_gateway_resource.life_tracker_resource
  id = local.imp_path["tracker"]
}
import {
  for_each = toset(local.http_methods)
  to       = aws_api_gateway_method.life_tracker_method[each.key]
  id       = "${local.imp_path["tracker"]}/${each.key}"
}
import {
  for_each = toset(["GET", "POST"])
  to       = aws_api_gateway_integration.life_tracker_integration[each.key]
  id       = "${local.imp_path["tracker"]}/${each.key}"
}
import {
  to = aws_api_gateway_integration_response.life_tracker_get_integration_response
  id = "${local.imp_path["tracker"]}/GET/200"
}
import {
  to = aws_api_gateway_integration_response.life_tracker_post_integration_response
  id = "${local.imp_path["tracker"]}/POST/200"
}
import {
  to = aws_api_gateway_integration.life_tracker_options_integration
  id = "${local.imp_path["tracker"]}/OPTIONS"
}
import {
  to = aws_api_gateway_method_response.life_tracker_options_method_response
  id = "${local.imp_path["tracker"]}/OPTIONS/200"
}
import {
  to = aws_api_gateway_integration_response.life_tracker_options_response
  id = "${local.imp_path["tracker"]}/OPTIONS/200"
}

# /nutrition
import {
  to = aws_api_gateway_resource.nutrition
  id = local.imp_path["nutrition"]
}
import {
  for_each = toset(local.http_methods)
  to       = aws_api_gateway_method.nutrition[each.key]
  id       = "${local.imp_path["nutrition"]}/${each.key}"
}
import {
  for_each = toset(["GET", "POST"])
  to       = aws_api_gateway_integration.nutrition[each.key]
  id       = "${local.imp_path["nutrition"]}/${each.key}"
}
import {
  to = aws_api_gateway_integration.nutrition_options
  id = "${local.imp_path["nutrition"]}/OPTIONS"
}
import {
  to = aws_api_gateway_method_response.nutrition_options
  id = "${local.imp_path["nutrition"]}/OPTIONS/200"
}
import {
  to = aws_api_gateway_integration_response.nutrition_options
  id = "${local.imp_path["nutrition"]}/OPTIONS/200"
}

# /checklist, /energy
import {
  for_each = toset(local.tool_paths)
  to       = aws_api_gateway_resource.tool[each.key]
  id       = local.imp_path[each.key]
}
import {
  for_each = local.tool_methods
  to       = aws_api_gateway_method.tool[each.key]
  id       = "${local.imp_path[each.value.tool]}/${each.value.method}"
}
import {
  for_each = local.tool_lambda_methods
  to       = aws_api_gateway_integration.tool[each.key]
  id       = "${local.imp_path[each.value.tool]}/${each.value.method}"
}
import {
  for_each = toset(local.tool_paths)
  to       = aws_api_gateway_integration.tool_options[each.key]
  id       = "${local.imp_path[each.key]}/OPTIONS"
}
import {
  for_each = toset(local.tool_paths)
  to       = aws_api_gateway_method_response.tool_options[each.key]
  id       = "${local.imp_path[each.key]}/OPTIONS/200"
}
import {
  for_each = toset(local.tool_paths)
  to       = aws_api_gateway_integration_response.tool_options[each.key]
  id       = "${local.imp_path[each.key]}/OPTIONS/200"
}

# The stage and the deployment it serves. A deployment can't be looked up by
# name; its ID is not account data.
import {
  to = aws_api_gateway_deployment.life_tracker_deployment
  id = "${local.imp_api}/w3sbe9"
}
import {
  to = aws_api_gateway_stage.life_tracker_stage
  id = "${local.imp_api}/${var.environment}"
}
import {
  to = aws_api_gateway_method_settings.life_tracker_throttle
  id = "${local.imp_api}/${var.environment}/*/*"
}
