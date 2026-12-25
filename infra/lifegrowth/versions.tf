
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
  # State in S3 (#179); infra/bootstrap creates the bucket. Versioned, so
  # every older state stays recoverable.
  backend "s3" {
    bucket       = "setsuna-terraform-state"
    key          = "lifegrowth.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

# AWS Provider Configuration
provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = "Life Tracker MVP"
      ManagedBy = "Terraform"
    }
  }
}
