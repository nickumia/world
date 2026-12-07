
terraform {
  # Matches the TF Cloud workspace and CI (.github/workflows/terraform-stack.yml).
  required_version = "~> 1.17.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~>6.28"
    }
  }
  cloud {
    organization = "kamutiv"

    workspaces {
      name = "lifegrowth"
    }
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
