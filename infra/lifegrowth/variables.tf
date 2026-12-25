
variable "data_bucket_name" {
  description = "Private S3 bucket (created here) that holds life_tracker_data.json"
  type        = string
  default     = "kamutiv-life-tracker-data"
}

variable "google_client_id" {
  description = "OAuth 2.0 Web client ID from Google Cloud; ID tokens must be issued to it"
  type        = string
}

variable "allowed_emails" {
  description = "Owner Google accounts: full access to every tool. Invited members live in the users table instead. Set in the TFVARS_LIFEGROWTH secret, not in the repo."
  type        = list(string)
  sensitive   = true

  validation {
    condition     = length(var.allowed_emails) > 0
    error_message = "Set at least one owner email, or nobody can use the tracker."
  }
}

variable "tracker_accepts_entries" {
  description = "The life tracker (/tracker) is archived. false: its data stays readable but new entries are refused. true: the forms work again."
  type        = bool
  default     = false
}

variable "cors_origins" {
  description = "Sites whose pages may read the tools API's answers in a browser. The lambda answers with these; the permission check before a call (OPTIONS) stays open, since it returns no data."
  type        = list(string)
  default     = ["https://setsunaya.com", "http://localhost:4321"]

  validation {
    condition     = length(var.cors_origins) > 0
    error_message = "List at least one site, or no page can read the API."
  }
}

variable "throttle_rate" {
  description = "Steady requests per second across the whole tools API, everyone together. This sets the worst-case API Gateway bill if someone floods it: 2/s is about 5M requests, ~$18, a month."
  type        = number
  default     = 2
}

variable "throttle_burst" {
  description = "Requests the whole tools API accepts at once above the steady rate. Several times person_burst, so one person's burst leaves room for others."
  type        = number
  default     = 30
}

variable "person_rate" {
  description = "Steady requests per second for one signed-in person, checked in the lambda (#196). Below throttle_rate, so one person can't take the whole shared limit."
  type        = number
  default     = 1

  validation {
    condition     = var.person_rate > 0
    error_message = "person_rate must be above 0."
  }
}

variable "person_burst" {
  description = "Requests one person can send at once before person_rate applies. A page load sends a handful (analytics sends 3)."
  type        = number
  default     = 10

  validation {
    condition     = var.person_burst >= 1
    error_message = "person_burst must be at least 1."
  }
}

variable "alert_email" {
  description = "Where error alarms and budget emails go (alerts.tf). Public already, and forwarded to the owner's inbox by infra/site (mail.tf)."
  type        = string
  default     = "hello@setsunaya.com"
}

variable "monthly_budget_usd" {
  description = "Monthly AWS cost for the whole account that would be surprising (#242). alerts.tf emails when the month is forecast to pass it, when it has, and at three times it. 20 leaves room for the yearly domain renewal (about $13)."
  type        = number
  default     = 20

  validation {
    condition     = var.monthly_budget_usd > 0
    error_message = "monthly_budget_usd must be above 0."
  }
}

variable "environment" {
  description = "Environment name"
  type        = string
  default     = "dev"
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

# Outputs
output "api_gateway_url" {
  description = "URL of the API Gateway endpoint"
  value       = "https://${aws_api_gateway_rest_api.life_tracker_api.id}.execute-api.${var.aws_region}.amazonaws.com/${aws_api_gateway_stage.life_tracker_stage.stage_name}/tracker"
}

output "s3_bucket_name" {
  description = "Name of the S3 bucket"
  value       = aws_s3_bucket.life_tracker_data.bucket
}

output "lambda_function_name" {
  description = "Name of the Lambda function"
  value       = aws_lambda_function.life_tracker_lambda.function_name
}
