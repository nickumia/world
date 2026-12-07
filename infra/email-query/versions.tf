terraform {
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
  # Its own workspace, so a plan here can never touch infra/lifegrowth.
  cloud {
    organization = "kamutiv"

    workspaces {
      name = "email-query"
    }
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
