output "user_name" {
  description = "IAM username to use when signing in."
  value       = aws_iam_user.admin.name
}

output "console_sign_in_url" {
  description = "Account-specific IAM sign-in page."
  value       = "https://${var.aws_account_id}.signin.aws.amazon.com/console/"
}

output "initial_password" {
  description = "Generated initial password; change it at first sign-in."
  value       = aws_iam_user_login_profile.admin.password
  sensitive   = true
}
