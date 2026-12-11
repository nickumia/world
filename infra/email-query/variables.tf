variable "google_client_id" {
  description = "OAuth 2.0 Web client ID from Google Cloud (the same one the other tools use)"
  type        = string
}

variable "allowed_emails" {
  description = "Google accounts allowed to manage talks and read the lists. Set in the TFVARS_EMAIL_QUERY secret, not in the repo."
  type        = list(string)
  sensitive   = true

  validation {
    condition     = length(var.allowed_emails) > 0
    error_message = "Set at least one allowed email, or nobody can read the lists."
  }
}

variable "cors_origins" {
  description = "Sites allowed to call the API from a browser"
  type        = list(string)
  default     = ["https://setsunaya.com", "https://kamutiv.com", "https://www.kamutiv.com", "http://localhost:4321"]
}

# Whole-API limits (API Gateway HTTP APIs throttle per stage, not per caller).
# Sized for a room of people all submitting in the same minute.
variable "throttle_rate" {
  description = "Steady requests per second across the whole API"
  type        = number
  default     = 10
}

variable "throttle_burst" {
  description = "Requests allowed in a burst above the steady rate"
  type        = number
  default     = 50
}

variable "aws_region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

output "api_endpoint" {
  description = "Base URL of the API; set it as the EMAIL_QUERY_ENDPOINT GitHub variable"
  value       = aws_apigatewayv2_api.email_query.api_endpoint
}

output "lambda_function_name" {
  value = aws_lambda_function.email_query.function_name
}
