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
  }
  # Its own state file, so a plan here can never touch the other stacks.
  # State in S3 (#179); infra/bootstrap creates the bucket. Versioned, so
  # every older state stays recoverable.
  backend "s3" {
    bucket       = "setsuna-terraform-state"
    key          = "site.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  # CloudFront certificates and Route 53 Domains both live in us-east-1.
  region = "us-east-1"

  default_tags {
    tags = {
      Project   = "Site"
      ManagedBy = "Terraform"
    }
  }
}

# The mail resources (mail.tf) keep the tags they had as their own stack.
provider "aws" {
  alias  = "mail"
  region = "us-east-1"

  default_tags {
    tags = {
      Project   = "Setsuna Mail"
      ManagedBy = "Terraform"
    }
  }
}
