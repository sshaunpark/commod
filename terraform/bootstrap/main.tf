provider "aws" {
  region              = var.aws_region
  profile             = var.aws_profile
  allowed_account_ids = [var.aws_account_id]

  default_tags {
    tags = {
      Project   = "commod"
      ManagedBy = "Terraform"
    }
  }
}

resource "aws_iam_user" "admin" {
  name = var.admin_user_name
}

# Interactive administrator access for this AWS account.
# GitHub Actions will get a separate role scoped to its pipeline tasks.
resource "aws_iam_user_policy_attachment" "admin" {
  user       = aws_iam_user.admin.name
  policy_arn = "arn:aws:iam::aws:policy/AdministratorAccess"
}

resource "aws_iam_user_login_profile" "admin" {
  user                    = aws_iam_user.admin.name
  password_length         = 32
  password_reset_required = true
}
