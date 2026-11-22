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

data "aws_iam_user" "admin" {
  user_name = var.admin_user_name
}

data "aws_secretsmanager_secret" "eia" {
  name = "${var.project_name}/eia/api_key"
}

locals {
  namespace            = var.project_name
  seed_service_account = "${var.project_name}-storage-seed"
  backtest_bucket      = "${var.project_name}-${var.aws_account_id}-${var.aws_region}-backtests"
  dash_node_port       = 30050
}
