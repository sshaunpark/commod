output "ecr_repository_url" {
  description = "Destination for the project's Docker images."
  value       = aws_ecr_repository.commod.repository_url
}

output "github_actions_role_arn" {
  description = "Role the master-branch GitHub workflow uses to publish images."
  value       = aws_iam_role.github_actions.arn
}

output "github_oidc_subject" {
  description = "Exact GitHub workflow identity accepted by the AWS trust rule."
  value       = local.github_oidc_subject
}
