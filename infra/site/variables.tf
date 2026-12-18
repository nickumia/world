# Only mail.tf uses variables. They come from the TFVARS_SITE secret
# (infra/README.md); terraform.tfvars.example is its template.

variable "forward_to" {
  description = "Private inbox that mail to the aliases is forwarded to. Set in the TFVARS_SITE secret, never in the repo."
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

variable "dmarc_rua" {
  description = "Address for DMARC aggregate reports (public in DNS: use one meant for reports). Empty: no reports."
  type        = string
  default     = ""
}
