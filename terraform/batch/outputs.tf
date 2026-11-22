output "job_queue" {
  value = aws_batch_job_queue.dummy.arn
}

output "job_definition" {
  value = aws_batch_job_definition.dummy.arn
}

output "container_image" {
  value = local.image
}

output "backtest_storage_root" {
  value = local.storage_root
}

output "max_vcpus" {
  value = var.max_vcpus
}
