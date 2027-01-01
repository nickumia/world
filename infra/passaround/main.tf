# Email sign-ups for talks (setsunaya.com/talk?t=<slug>), managed from the
# private /talks tool. The tool is Passaround, which lives in its own repo
# (github.com/nickumia/passaround) so others can run it; this stack runs its
# Terraform module with this site's names and settings. See README.md.
# Nothing here can reach the lifegrowth data bucket: separate role, separate
# state. It does read the tools' invite list (life-tracker-users), to let
# invited members host talks (#229).
#
# To update Passaround: change the ref below and the pin in package.json
# (the pages) together, to the same commit or release tag.

module "passaround" {
  source = "git::https://github.com/nickumia/passaround.git//infra?ref=def0b70e174a52d248c01dc8ac6d6c7646d2877e"

  # The names this stack had before Passaround moved out, so nothing is
  # replaced. The tables hold hosts' lists and can't be deleted anyway.
  names = {
    talks_table   = "email-query-talks"
    signups_table = "email-query-signups"
    logos_table   = "setsuna-talk-logos"
    ticket_secret = "/setsuna/generated/talks-ticket-secret" # CI's plan role may read only this folder (infra/bootstrap)
    role          = "email_query_lambda_role"
    role_policy   = "email_query_lambda_policy"
    function      = "email_query_api" # infra/lifegrowth/alerts.tf watches it by this name
    layer         = "setsuna-talks-deps"
    api           = "email-query"
  }

  google_client_id = var.google_client_id
  allowed_emails   = var.allowed_emails
  cors_origins     = var.cors_origins
  throttle_rate    = var.throttle_rate
  throttle_burst   = var.throttle_burst

  # Members: the tools' invite list, where "talks" on an invite lets them host.
  members_table_name = var.users_table_name
  member_tool        = "talks"

  # The tools' 30-day sign-in (infra/lifegrowth/README_TRACKER.md), shared
  # with the other tools.
  session_secret_parameter = var.session_secret_parameter
  session = {
    issuer   = "https://setsunaya.com/tools"
    audience = "setsuna-tools"
    header   = "X-Setsuna-Session"
  }

  # The layer is built from this stack's own requirements.lock by
  # build_layer.sh, which CI runs before the plan.
  deps_layer_dir = "${path.module}/build/layer"
}

# Where everything was before it moved into the module, so Terraform moves
# the state instead of replacing anything.
moved {
  from = aws_dynamodb_table.talks
  to   = module.passaround.aws_dynamodb_table.talks
}
moved {
  from = aws_dynamodb_table.signups
  to   = module.passaround.aws_dynamodb_table.signups
}
moved {
  from = aws_dynamodb_table.logos
  to   = module.passaround.aws_dynamodb_table.logos
}
moved {
  from = random_password.ticket_secret
  to   = module.passaround.random_password.ticket_secret
}
moved {
  from = aws_ssm_parameter.ticket_secret
  to   = module.passaround.aws_ssm_parameter.ticket_secret
}
moved {
  from = aws_iam_role.email_query
  to   = module.passaround.aws_iam_role.this
}
moved {
  from = aws_iam_role_policy.email_query
  to   = module.passaround.aws_iam_role_policy.this
}
moved {
  from = aws_cloudwatch_log_group.email_query
  to   = module.passaround.aws_cloudwatch_log_group.this
}
moved {
  from = aws_lambda_layer_version.deps
  to   = module.passaround.aws_lambda_layer_version.deps
}
moved {
  from = aws_lambda_function.email_query
  to   = module.passaround.aws_lambda_function.this
}
moved {
  from = aws_apigatewayv2_api.email_query
  to   = module.passaround.aws_apigatewayv2_api.this
}
moved {
  from = aws_apigatewayv2_integration.email_query
  to   = module.passaround.aws_apigatewayv2_integration.this
}
moved {
  from = aws_apigatewayv2_route.email_query
  to   = module.passaround.aws_apigatewayv2_route.this
}
moved {
  from = aws_apigatewayv2_stage.email_query
  to   = module.passaround.aws_apigatewayv2_stage.this
}
moved {
  from = aws_lambda_permission.email_query
  to   = module.passaround.aws_lambda_permission.this
}
