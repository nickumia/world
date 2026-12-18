# Error alerts for the billing lambda, on the shared setsuna-alerts topic
# (infra/lifegrowth/alerts.tf). A failing webhook means someone paid and
# their tool didn't open (Stripe keeps retrying for days), so it should be an
# email, not a report from them. The topic is named, not looked up, so a plan
# here works before or without lifegrowth's apply; until the topic exists
# the alarms just have nobody to tell.

locals {
  alerts_topic = "arn:aws:sns:${var.aws_region}:${data.aws_caller_identity.current.account_id}:setsuna-alerts"

  billing_alarms = {
    "billing-lambda-errors" = {
      description = "The billing lambda (requests, payments, Stripe webhook) crashed or timed out"
      namespace   = "AWS/Lambda"
      metric      = "Errors"
      dimensions  = { FunctionName = aws_lambda_function.billing.function_name }
      threshold   = 1
    }
    "billing-api-5xx" = {
      description = "The billing API answered with server errors (5xx); a failed Stripe webhook shows up here"
      namespace   = "AWS/ApiGateway"
      metric      = "5xx"
      dimensions  = { ApiId = aws_apigatewayv2_api.billing.id }
      threshold   = 1
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "billing" {
  for_each = local.billing_alarms

  alarm_name          = "setsuna-${each.key}"
  alarm_description   = each.value.description
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = each.value.dimensions
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = each.value.threshold
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [local.alerts_topic]
  ok_actions          = [local.alerts_topic]
}
