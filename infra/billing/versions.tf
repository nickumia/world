terraform {
  # Matches CI (.github/workflows/infra.yml).
  required_version = "~> 1.17.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~>6.28"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~>2.7"
    }
    random = {
      source  = "hashicorp/random"
      version = "~>3.7"
    }
    # Stripe's official provider (docs.stripe.com/terraform): the products,
    # prices, webhook endpoint and customer portal live here, not in the
    # Dashboard. Pinned exactly while it's 0.x.
    stripe = {
      source  = "stripe/stripe"
      version = "0.4.0"
    }
  }
  # Its own state file, so nothing here can touch the other stacks.
  backend "s3" {
    bucket       = "setsuna-terraform-state"
    key          = "billing.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = "Billing"
      ManagedBy = "Terraform"
    }
  }
}

# The key comes from the STRIPE_API_KEY environment variable, set by CI from
# a GitHub secret (README.md): a read-only restricted key for pull request
# plans, a write key for applies. Never put a key in a .tf or .tfvars file.
# Sandbox or live is decided by the key alone, so check stripe_mode matches.
provider "stripe" {}
