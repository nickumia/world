output "api_endpoint" {
  description = "Base URL of the API; set it as the BILLING_ENDPOINT GitHub variable"
  value       = aws_apigatewayv2_api.billing.api_endpoint
}

output "lambda_function_name" {
  value = aws_lambda_function.billing.function_name
}

output "prices" {
  description = "Stripe price IDs per tool and plan"
  value       = { for k, p in stripe_price.tool : k => p.id }
}

output "tier_prices" {
  description = "Stripe price IDs per tool count and plan"
  value       = { for k, p in stripe_price.tier : k => p.id }
}

output "tech_help_price" {
  description = "Stripe price for a 1:1 tech help session, for invoices made in the Dashboard"
  value       = one(stripe_price.tech_help[*].id)
}
