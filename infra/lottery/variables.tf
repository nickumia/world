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
  description = "Name shown as the sender (also the subject's fixed tag in daily.py)"
  type        = string
  default     = "nickumia's Picks"
}

variable "reply_to" {
  description = "Where a reply goes. Set in the TF Cloud workspace (sensitive), never in the repo; also add it to the LOG_MASKS repo secret."
  type        = string
  default     = ""
  sensitive   = true
}

variable "dmarc_rua" {
  description = "Address for DMARC aggregate reports (public in DNS: use one meant for reports). Empty: no reports."
  type        = string
  default     = ""
}

variable "schedule" {
  description = "When the email goes out (EventBridge Scheduler cron, Eastern time)"
  type        = string
  default     = "cron(0 5 * * ? *)"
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
