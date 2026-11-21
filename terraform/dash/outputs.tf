output "deployed_image" {
  value = local.image
}

output "namespace" {
  value = kubernetes_namespace_v1.commod.metadata[0].name
}

output "deployment" {
  value = kubernetes_deployment_v1.dash.metadata[0].name
}

output "storage_volume_id" {
  value = local.infrastructure.storage_volume_id
}

output "port_forward_command" {
  value = "kubectl --namespace ${local.namespace} port-forward service/dash 8050:8050"
}
