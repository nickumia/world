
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

variable "throttle_rate" {
  description = "Steady requests per second across the whole tools API"
  type        = number
  default     = 2
}

variable "throttle_burst" {
  description = "Requests allowed in a burst above the steady rate"
  type        = number
  default     = 10
}

variable "environment" {
  description = "Environment name"
  type        = string
  default     = "dev"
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
