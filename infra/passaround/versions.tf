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
  }
  # Its own state file, so a plan here can never touch infra/lifegrowth.
  # State in S3 (#179); infra/bootstrap creates the bucket. Versioned, so
  # every older state stays recoverable.
  backend "s3" {
    bucket       = "setsuna-terraform-state"
    key          = "email-query.tfstate" # the stack's name before it became passaround; kept so the state stays put
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = "Email Query"
      ManagedBy = "Terraform"
    }
  }
}
