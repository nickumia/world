# Account-specific IDs. Set them in the TFVARS_SITE secret
# (terraform.tfvars.example), never in the repo (its Actions logs are public).

variable "kamutiv_zone_id" {
  description = "Route 53 hosted zone ID of kamutiv.com"
  type        = string
}

variable "setsunaya_zone_id" {
  description = "Route 53 hosted zone ID of setsunaya.com"
  type        = string
}

variable "distribution_id" {
  description = "CloudFront distribution ID of the site (starts with E)"
  type        = string
}

variable "certificate_arn" {
  description = "ARN of the current kamutiv.com ACM certificate in us-east-1. It contains the account ID."
  type        = string
  sensitive   = true
}
