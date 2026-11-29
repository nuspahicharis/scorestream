provider "aws" {
  region = var.aws_region

  # Credentials come from the AWS CLI profile (AWS_PROFILE), never from code.
  default_tags {
    tags = {
      project     = var.project_name
      environment = var.environment
      managed_by  = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}