resource "kubernetes_service_account_v1" "dash" {
  metadata {
    name      = "dash"
    namespace = kubernetes_namespace_v1.commod.metadata[0].name
  }
  automount_service_account_token = false
}

resource "kubernetes_deployment_v1" "dash" {
  metadata {
    name      = "dash"
    namespace = kubernetes_namespace_v1.commod.metadata[0].name
  }

  spec {
    replicas = 1
    strategy { type = "Recreate" }

    selector {
      match_labels = { app = "dash" }
    }

    template {
      metadata {
        labels = { app = "dash" }
      }

      spec {
        service_account_name            = kubernetes_service_account_v1.dash.metadata[0].name
        automount_service_account_token = false

        security_context {
          run_as_user     = 10001
          run_as_group    = 10001
          run_as_non_root = true
          fs_group        = 10001
        }

        container {
          name    = "dash"
          image   = local.image
          command = ["gunicorn"]
          args    = ["--config", "dash_app/gunicorn_config.py", "dash_app.app:server"]

          port {
            name           = "http"
            container_port = 8050
          }

          env {
            name  = "AWS_EC2_METADATA_DISABLED"
            value = "true"
          }

          env {
            name  = "BACKTEST_STORAGE_ROOT"
            value = local.infrastructure.backtest_storage_root
          }

          resources {
            requests = { cpu = "250m", memory = "512Mi" }
            limits   = { cpu = "1", memory = "1Gi" }
          }

          security_context {
            allow_privilege_escalation = false
            read_only_root_filesystem  = true
            capabilities { drop = ["ALL"] }
          }

          startup_probe {
            http_get {
              path = "/_dash-layout"
              port = "http"
            }
            period_seconds    = 5
            timeout_seconds   = 5
            failure_threshold = 36
          }
          readiness_probe {
            http_get {
              path = "/_dash-layout"
              port = "http"
            }
            period_seconds  = 10
            timeout_seconds = 5
          }
          liveness_probe {
            http_get {
              path = "/"
              port = "http"
            }
            period_seconds    = 20
            timeout_seconds   = 5
            failure_threshold = 3
          }

          volume_mount {
            name       = "storage"
            mount_path = "/app/storage"
          }
          volume_mount {
            name       = "cache"
            mount_path = "/app/storage/cache"
          }
          volume_mount {
            name       = "tmp"
            mount_path = "/tmp"
          }
        }

        volume {
          name = "storage"
          persistent_volume_claim {
            claim_name = kubernetes_persistent_volume_claim_v1.storage.metadata[0].name
          }
        }
        volume {
          name = "cache"
          empty_dir { size_limit = "256Mi" }
        }
        volume {
          name = "tmp"
          empty_dir { size_limit = "64Mi" }
        }
      }
    }
  }

  depends_on = [kubernetes_job_v1.seed]
  timeouts {
    create = "10m"
    update = "10m"
  }
}

resource "kubernetes_service_v1" "dash" {
  metadata {
    name      = "dash"
    namespace = kubernetes_namespace_v1.commod.metadata[0].name
  }

  spec {
    type     = "ClusterIP"
    selector = { app = "dash" }
    port {
      port        = 8050
      target_port = "http"
    }
  }
}
