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
  backend "s3" {
    bucket       = "setsuna-terraform-state"
    key          = "mail.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = "Setsuna Mail"
      ManagedBy = "Terraform"
    }
  }
}
