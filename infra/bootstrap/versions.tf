terraform {
  required_version = "~> 1.17.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~>6.28"
    }
  }

  # Lives in the bucket this stack creates. The first run uses local state
  # and then moves it here (see bootstrap.sh). CI never runs this stack: it
  # is applied by hand with admin access (infra.yml skips it).
  backend "s3" {
    bucket       = "setsunaya-terraform-state"
    key          = "bootstrap.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = "us-east-1"

  default_tags {
    tags = {
      Project   = "Bootstrap"
      ManagedBy = "Terraform"
    }
  }
}
