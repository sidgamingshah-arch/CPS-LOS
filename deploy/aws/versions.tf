# Helix AWS reference (Theme S, docs/DEPLOYMENT-AWS.md). One root module, no sub-modules and no backend block here:
# the bank names its own state backend (an encrypted S3 bucket with locking) in an optional deploy/aws/backend.tf that
# holds only `terraform { backend "<type>" {} }`, its settings given at `terraform init -backend-config=...` (P1).
# Every version is pinned exactly (P1). scripts/check_deploy_templates.py checks every criterion offline.

terraform {
  required_version = "= 1.9.8"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 5.82.2"
    }
  }
}

# The region is an input with no default: no provider block names a region literal (residency is the bank's choice).
provider "aws" {
  region = var.region

  default_tags {
    tags = {
      application = "helix"
      managed-by  = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}
