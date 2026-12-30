# Alerts, emailed to var.alert_email (hello@setsunaya.com forwards to the
# owner's inbox, infra/site/mail.tf). Two kinds:
#   - errors: the tools and talks lambdas failing, or their APIs answering
#     5xx, so a breakage shows up as an email instead of a person's report.
#   - cost: a monthly AWS budget for the whole account (#242), so a jump
#     shows up as an email instead of on the bill. Budgets need no billing
#     preference turned on, unlike an EstimatedCharges alarm.
# The talks API lives in infra/email-query; it's watched from here so every
# alert shares one topic (one confirmation email) and neither stack's plan
# depends on the other's apply.
#
# After the first apply, AWS emails a confirmation link for the topic: click
# it once, or the error alarms have nobody to tell. Budget emails need no
# confirmation.

resource "aws_sns_topic" "alerts" {
  name = "setsuna-alerts"
}

resource "aws_sns_topic_subscription" "alerts_email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# Looked up by name, so a plan here works whatever infra/email-query is doing.
data "aws_apigatewayv2_apis" "talks" {
  name          = "email-query"
  protocol_type = "HTTP"
}

locals {
  # One alarm each. threshold: how many in 5 minutes counts as broken.
  # Lambda Errors are crashes and timeouts (handled errors answer 500 and
  # count under the API's 5xx instead). The API counts include the 503s a
  # sign-in check gives when Google's keys can't be fetched, hence 3, not 1.
  error_alarms = {
    "tools-lambda-errors" = {
      name        = "Setsuna tools: server crashed"
      description = "The tools lambda (checklist, nutrition, fitness, energy) crashed or timed out"
      namespace   = "AWS/Lambda"
      metric      = "Errors"
      dimensions  = { FunctionName = aws_lambda_function.life_tracker_lambda.function_name }
      threshold   = 1
    }
    "tools-api-5xx" = {
      name        = "Setsuna tools: server errors"
      description = "The tools API answered with server errors (5xx)"
      namespace   = "AWS/ApiGateway"
      metric      = "5XXError"
      dimensions  = { ApiName = aws_api_gateway_rest_api.life_tracker_api.name }
      threshold   = 3
    }
    "talks-lambda-errors" = {
      name        = "Setsuna talks: server crashed"
      description = "The talks lambda (sign-up form, /talks) crashed or timed out"
      namespace   = "AWS/Lambda"
      metric      = "Errors"
      dimensions  = { FunctionName = "email_query_api" }
      threshold   = 1
    }
    "talks-api-5xx" = {
      name        = "Setsuna talks: server errors"
      description = "The talks API answered with server errors (5xx)"
      namespace   = "AWS/ApiGateway"
      metric      = "5xx"
      dimensions  = { ApiId = one(data.aws_apigatewayv2_apis.talks.ids) }
      threshold   = 3
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "errors" {
  for_each = local.error_alarms

  # The name is the email's subject line, so it says what broke in words.
  alarm_name          = each.value.name
  alarm_description   = each.value.description
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = each.value.dimensions
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = each.value.threshold
  comparison_operator = "GreaterThanOrEqualToThreshold"
  # No requests means no data, which is fine, not an alarm.
  treat_missing_data = "notBreaching"
  alarm_actions      = [aws_sns_topic.alerts.arn]
  ok_actions         = [aws_sns_topic.alerts.arn]
}

# The whole account's monthly cost (#242): an email when the month is
# forecast to pass the budget, when it has, and a "look now" one at three
# times the budget.
resource "aws_budgets_budget" "monthly" {
  name         = "setsuna-monthly"
  budget_type  = "COST"
  limit_amount = format("%.1f", var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 300
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }
}
