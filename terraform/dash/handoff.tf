# One-time handoff to kubectl. These blocks forget state without deleting any
# Kubernetes objects. New deployments use kubernetes/dash/, not this directory.
removed {
  from = kubernetes_namespace_v1.commod
  lifecycle { destroy = false }
}

removed {
  from = kubernetes_persistent_volume_v1.storage
  lifecycle { destroy = false }
}

removed {
  from = kubernetes_persistent_volume_claim_v1.storage
  lifecycle { destroy = false }
}

removed {
  from = kubernetes_service_account_v1.seed
  lifecycle { destroy = false }
}

removed {
  from = kubernetes_service_account_v1.dash
  lifecycle { destroy = false }
}

removed {
  from = kubernetes_job_v1.seed
  lifecycle { destroy = false }
}

removed {
  from = kubernetes_deployment_v1.dash
  lifecycle { destroy = false }
}

removed {
  from = kubernetes_service_v1.dash
  lifecycle { destroy = false }
}

removed {
  from = kubernetes_pod_disruption_budget_v1.dash
  lifecycle { destroy = false }
}
