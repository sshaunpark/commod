# Uses standard AWS credentials. Locally, select the commod profile with AWS_PROFILE.
# A future CI deployment can use temporary role credentials without a local profile.
provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.aws_account_id]

  default_tags {
    tags = {
      Project   = var.project_name
      ManagedBy = "Terraform"
    }
  }
}
