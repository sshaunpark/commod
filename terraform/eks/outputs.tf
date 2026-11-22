output "cluster_name" {
  value = aws_eks_cluster.commod.name
}

output "aws_region" {
  value = var.aws_region
}

output "aws_account_id" {
  value = var.aws_account_id
}

output "project_name" {
  value = var.project_name
}

output "namespace" {
  value = local.namespace
}

output "seed_service_account" {
  value = local.seed_service_account
}

output "backtest_storage_root" {
  value = "s3://${local.backtest_bucket}"
}

output "eia_api_key_secret_arn" {
  value = data.aws_secretsmanager_secret.eia.arn
}

output "storage_volume_id" {
  value = aws_ebs_volume.storage.id
}

output "storage_zone" {
  value = aws_ebs_volume.storage.availability_zone
}

output "storage_size_gib" {
  value = aws_ebs_volume.storage.size
}

output "dash_node_port" {
  value = local.dash_node_port
}

output "dash_hostname" {
  value = aws_lb.dash.dns_name
}
