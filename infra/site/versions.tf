terraform {
  # Matches the TF Cloud workspace and CI (.github/workflows/infra.yml).
  required_version = "~> 1.17.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~>6.28"
    }
  }
  # Its own workspace, so a plan here can never touch the other stacks.
  cloud {
    organization = "kamutiv"

    workspaces {
      name = "world_domains"
    }
  }
}

provider "aws" {
  # CloudFront certificates and Route 53 Domains both live in us-east-1.
  region = "us-east-1"

  # No default_tags yet: Phase 1 must not change anything, and tagging
  # would update every resource. Add Project = "Site" in Phase 2.
}
