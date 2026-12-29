terraform {
  required_version = "~> 1.17"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.75.0, < 7.0.0"
    }
  }

  # State lives in the owner's shared state bucket under project48/infra-approval/, with S3 native
  # locking. The bucket name contains the account ID, so it comes from the gitignored backend.hcl
  # (copy backend.hcl.example):  terraform init -backend-config=backend.hcl
  # CI runs init -backend=false and never touches state.
  backend "s3" {}
}

# Credentials come from the environment (AWS_PROFILE), never from this file. The owner applies as
# rl-apply; Claude plans as rl-plan with -lock=false.
provider "aws" {
  region = var.region
  default_tags {
    tags = local.tags
  }
}
