output "ecr_repository_url" {
  description = "Destination for the project's Docker images."
  value       = aws_ecr_repository.commod.repository_url
}

output "backtest_storage_root" {
  description = "Storage root for price snapshots and backtest run artifacts."
  value       = "s3://${aws_s3_bucket.backtests.id}"
}

output "eia_api_key_secret_arn" {
  description = "Secrets Manager location of the EIA API key."
  value       = aws_secretsmanager_secret.eia_api_key.arn
}

output "github_actions_role_arn" {
  description = "Role the master-branch GitHub workflow uses to publish images."
  value       = aws_iam_role.github_actions.arn
}

output "github_oidc_subject" {
  description = "Exact GitHub workflow identity accepted by the AWS trust rule."
  value       = local.github_oidc_subject
}
