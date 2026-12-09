variable "recipients" {
  description = "Who gets the email. Set in the TF Cloud workspace (HCL, sensitive), never in the repo."
  type        = list(string)
  sensitive   = true

  validation {
    condition     = length(var.recipients) > 0
    error_message = "Set at least one recipient."
  }
}

variable "domain" {
  description = "Domain the email comes from; its DNS must be a Route 53 zone in this account"
  type        = string
  default     = "setsunaya.com"
}

variable "sender_name" {
  description = "Name shown as the sender"
  type        = string
  default     = "Daily Numbers"
}

variable "schedule" {
  description = "When the email goes out (EventBridge Scheduler cron, Eastern time)"
  type        = string
  default     = "cron(0 9 * * ? *)"
}

variable "aws_region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

output "lambda_function_name" {
  value = aws_lambda_function.daily.function_name
}

output "bucket" {
  value = aws_s3_bucket.data.bucket
}
