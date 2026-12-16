variable "forward_to" {
  description = "Private inbox that mail to the aliases is forwarded to. Set in the TFVARS_MAIL secret, never in the repo."
  type        = string
  sensitive   = true
}

variable "aliases" {
  description = "Local parts that receive mail at the domain, e.g. hello -> hello@setsunaya.com. The first is also the address forwards come from."
  type        = list(string)
  default     = ["hello"]

  validation {
    condition     = length(var.aliases) > 0
    error_message = "Set at least one alias."
  }
}

variable "domain" {
  description = "Domain that receives the mail; its DNS must be a Route 53 zone in this account, verified in SES by this stack"
  type        = string
  default     = "setsunaya.com"
}

variable "dmarc_rua" {
  description = "Address for DMARC aggregate reports (public in DNS: use one meant for reports). Empty: no reports."
  type        = string
  default     = ""
}

variable "aws_region" {
  description = "AWS region (must be one where SES receives mail)"
  type        = string
  default     = "us-east-1"
}
