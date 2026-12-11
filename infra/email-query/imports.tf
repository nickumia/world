# One-time adoption into the S3 state (#179): Terraform Cloud was down, so
# instead of copying its state, every existing resource is imported. Delete
# this file and .first-apply once that apply has run.
#
# Not imported: random_password.ticket_secret. Its import ID would be the
# secret itself, printed in the public CI log. A new one is generated instead;
# that only invalidates sign-up forms opened in the 4 hours before the apply.
#
# The HTTP API's integration and route IDs can't be looked up by name. They
# aren't account data.

locals {
  imp_api = "3lsp3z23ah"
  imp_routes = {
    "GET /signup"  = "spetv0d"
    "POST /signup" = "qhl3aui"
    "GET /talks"   = "avnsxji"
    "POST /talks"  = "ukd0ycp"
  }
}

import {
  to = aws_dynamodb_table.talks
  id = "email-query-talks"
}
import {
  to = aws_dynamodb_table.signups
  id = "email-query-signups"
}
import {
  to = aws_iam_role.email_query
  id = "email_query_lambda_role"
}
import {
  to = aws_iam_role_policy.email_query
  id = "email_query_lambda_role:email_query_lambda_policy"
}
import {
  to = aws_cloudwatch_log_group.email_query
  id = "/aws/lambda/email_query_api"
}
import {
  to = aws_lambda_function.email_query
  id = "email_query_api"
}
import {
  to = aws_lambda_permission.email_query
  id = "email_query_api/AllowExecutionFromAPIGateway"
}
import {
  to = aws_apigatewayv2_api.email_query
  id = local.imp_api
}
import {
  to = aws_apigatewayv2_integration.email_query
  id = "${local.imp_api}/3gey8uf"
}
import {
  for_each = local.imp_routes
  to       = aws_apigatewayv2_route.email_query[each.key]
  id       = "${local.imp_api}/${each.value}"
}
import {
  to = aws_apigatewayv2_stage.email_query
  id = "${local.imp_api}/$default"
}
