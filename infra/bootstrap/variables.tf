variable "state_bucket" {
  description = "S3 bucket for every stack's Terraform state. Must match the backend blocks."
  type        = string
  default     = "setsuna-terraform-state"
}

variable "github_repo" {
  description = "owner/repo whose Actions may assume the roles."
  type        = string
  default     = "nickumia/world"
}

variable "apply_environment" {
  description = "GitHub environment the apply jobs run in. Its approval rule is what makes an apply wait for a person; only jobs in it can assume the apply role."
  type        = string
  default     = "production"
}

variable "github_oidc_provider_arn" {
  description = "ARN of an existing GitHub Actions OIDC provider in the account. Empty: create one. bootstrap.sh fills this in when one exists."
  type        = string
  default     = ""
}

variable "site_bucket" {
  description = "Public site bucket the deploy uploads dist/ to."
  type        = string
  default     = "offline.kamutiv.com"
}

variable "data_bucket" {
  description = "Private data bucket; the deploy writes only nutrition_knowledge.json there."
  type        = string
  default     = "kamutiv-life-tracker-data"
}
