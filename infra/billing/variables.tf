variable "google_client_id" {
  description = "OAuth 2.0 Web client ID from Google Cloud (the same one the tools use)"
  type        = string
}

variable "allowed_emails" {
  description = "Owners: the only Google accounts that may open the requests page. They also see every tool already, so payment never changes their invite. Set in the TFVARS_BILLING secret, not in the repo."
  type        = list(string)
  sensitive   = true

  validation {
    condition     = length(var.allowed_emails) > 0
    error_message = "Set at least one allowed email, or nobody can review requests."
  }
}

variable "stripe_mode" {
  description = "\"test\" (the Stripe sandbox) or \"live\". The lambda refuses a Stripe key from the other mode, and ignores webhook events from it."
  type        = string
  default     = "test"

  validation {
    condition     = contains(["test", "live"], var.stripe_mode)
    error_message = "stripe_mode is \"test\" or \"live\"."
  }
}

variable "stripe_key_parameter" {
  description = "SSM SecureString holding the lambda's Stripe secret (or restricted) key. Created by hand, never by Terraform, so the key stays out of state (README.md)."
  type        = string
  default     = "/setsuna/billing/stripe-secret-key"
}

variable "session_secret_parameter" {
  description = "SSM SecureString holding the secret that signs the tools' 30-day sign-in, shared by the tools, talks and billing lambdas. Created by hand, never by Terraform, so it stays out of state (lifegrowth/README_TRACKER.md, Sessions). Until it exists, pages sign in with Google per tab as before."
  type        = string
  default     = "/setsuna/tools/session-secret"
}

variable "tools" {
  description = "Tools that can be requested and paid for, by their id in the invite table. Energy stays out until it keeps each person's data apart."
  type        = map(string)
  default = {
    checklist = "Checklist"
    nutrition = "Nutrition"
    talks     = "Looseleaf"
  }
}

variable "closed_tools" {
  description = "Tools closed to new invites: the request form shows them greyed out and refuses them. People who already have one keep it, and approved requests can still be paid for."
  type        = list(string)
  default     = ["nutrition"]
}

variable "tiers" {
  description = "Price for buying several tools in one checkout, keyed by how many (\"2\" = any two). Empty until set in TFVARS_BILLING; then each tool is priced alone."
  type = map(object({
    month_cents = number
    year_cents  = number
  }))
  default = {}

  validation {
    condition     = alltrue([for n in keys(var.tiers) : can(tonumber(n)) && tonumber(n) >= 2])
    error_message = "Tier keys are tool counts, 2 or more (\"2\", \"3\")."
  }
}

variable "monthly_price_cents" {
  description = "Price per tool per month, in US cents"
  type        = number
  default     = 100
}

variable "yearly_price_cents" {
  description = "Price per tool per year, in US cents"
  type        = number
  default     = 1000
}

variable "tech_help_price_cents" {
  description = "A 1:1 tech help session, invoiced from the Stripe Dashboard, in US cents. Set it in the TFVARS_BILLING secret; with none, the product isn't made."
  type        = number
  default     = null
}

variable "reasons" {
  description = "The request form's \"why this tool\" choices (one is required)"
  type        = list(string)
  default = [
    "I want to try it for myself",
    "Someone recommended it to me",
    "I need it for my family or household",
    "I need it for work or school",
    "Something else (tell me in the note)",
  ]
}

variable "pay_link_days" {
  description = "Days an approved invite's payment links stay open before it lapses"
  type        = number
  default     = 7
}

variable "invite_link_days" {
  description = "Days a personal invite link works if nobody uses it"
  type        = number
  default     = 30
}

variable "reminder_days" {
  description = "Days after approval that the one reminder goes out, if nothing's paid yet"
  type        = number
  default     = 4
}

variable "owner_notify" {
  description = "Address that gets a short note for each new request (it forwards to the owner's inbox)"
  type        = string
  default     = "hello@setsunaya.com"
}

variable "mail_domain" {
  description = "SES domain identity that the emails are sent from (verified in infra/site, mail.tf)"
  type        = string
  default     = "setsunaya.com"
}

variable "mail_from" {
  description = "From address of every email"
  type        = string
  default     = "invites@setsunaya.com"
}

variable "site_url" {
  description = "The site: the request page and the requests page live here"
  type        = string
  default     = "https://setsunaya.com"
}

variable "users_table_name" {
  description = "The tools' invite table (lifegrowth stack); payment adds and removes tools here"
  type        = string
  default     = "life-tracker-users"
}

variable "cors_origins" {
  description = "Sites allowed to call the API from a browser"
  type        = list(string)
  default     = ["https://setsunaya.com", "http://localhost:4321"]
}

variable "aws_region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}
