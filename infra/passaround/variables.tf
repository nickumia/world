variable "google_client_id" {
  description = "OAuth 2.0 Web client ID from Google Cloud (the same one the other tools use)"
  type        = string
}

variable "allowed_emails" {
  description = "Owners: Google accounts that may always host talks (members need the talks tool on their invite). Set in the TFVARS_PASSAROUND secret (or its old name, TFVARS_EMAIL_QUERY), not in the repo."
  type        = list(string)
  sensitive   = true

  validation {
    condition     = length(var.allowed_emails) > 0
    error_message = "Set at least one allowed email, or nobody can read the lists."
  }
}

variable "users_table_name" {
  description = "The tools' invite table (lifegrowth stack); members whose tools include \"talks\" may host talks"
  type        = string
  default     = "life-tracker-users"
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

variable "session_secret_parameter" {
  description = "SSM SecureString holding the secret that signs the tools' 30-day sign-in, shared by the tools, talks and billing lambdas. Created by hand, never by Terraform, so it stays out of state (lifegrowth/README_TRACKER.md, Sessions). Until it exists, pages sign in with Google per tab as before."
  type        = string
  default     = "/setsuna/tools/session-secret"
}

variable "aws_region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

output "api_endpoint" {
  description = "Base URL of the API; set it as the PASSAROUND_ENDPOINT GitHub variable"
  value       = module.passaround.api_endpoint
}

output "lambda_function_name" {
  value = module.passaround.lambda_function_name
}
