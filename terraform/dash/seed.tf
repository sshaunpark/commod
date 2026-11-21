resource "kubernetes_service_account_v1" "seed" {
  metadata {
    name      = local.infrastructure.seed_service_account
    namespace = kubernetes_namespace_v1.commod.metadata[0].name
  }
  automount_service_account_token = false
}

# One-time initialization, not a scheduled scraper. Only this account can read
# the EIA secret. Its value never passes through Terraform or a Kubernetes Secret.
resource "kubernetes_job_v1" "seed" {
  metadata {
    name      = "storage-seed"
    namespace = kubernetes_namespace_v1.commod.metadata[0].name
  }

  spec {
    backoff_limit           = 2
    active_deadline_seconds = 900

    template {
      metadata {
        labels = { app = "storage-seed" }
      }

      spec {
        service_account_name            = kubernetes_service_account_v1.seed.metadata[0].name
        automount_service_account_token = false
        restart_policy                  = "Never"

        security_context {
          run_as_user     = 10001
          run_as_group    = 10001
          run_as_non_root = true
          fs_group        = 10001
        }

        init_container {
          name    = "read-eia-key"
          image   = "public.ecr.aws/aws-cli/aws-cli:2.41.2"
          command = ["/bin/sh", "-ec"]
          args = [<<-SCRIPT
            umask 077
            aws secretsmanager get-secret-value \
              --secret-id "$EIA_SECRET_ARN" --region "$AWS_REGION" \
              --query SecretString --output text --no-cli-pager > /run/eia/api_key
          SCRIPT
          ]

          env {
            name  = "EIA_SECRET_ARN"
            value = local.infrastructure.eia_api_key_secret_arn
          }
          env {
            name  = "AWS_REGION"
            value = local.infrastructure.aws_region
          }

          resources {
            requests = { cpu = "50m", memory = "128Mi" }
            limits   = { cpu = "500m", memory = "256Mi" }
          }

          security_context {
            allow_privilege_escalation = false
            read_only_root_filesystem  = true
            capabilities { drop = ["ALL"] }
          }

          volume_mount {
            name       = "eia-key"
            mount_path = "/run/eia"
          }
        }

        container {
          name    = "scrape"
          image   = local.image
          command = ["/bin/sh", "-ec"]
          args = [<<-SCRIPT
            export EIA_API_KEY="$(cat /run/eia/api_key)"
            exec python -m data.eia.natgas.storage.scrape
          SCRIPT
          ]

          resources {
            requests = { cpu = "100m", memory = "256Mi" }
            limits   = { cpu = "1", memory = "1Gi" }
          }

          security_context {
            allow_privilege_escalation = false
            read_only_root_filesystem  = true
            capabilities { drop = ["ALL"] }
          }

          volume_mount {
            name       = "storage"
            mount_path = "/app/storage"
          }
          volume_mount {
            name       = "eia-key"
            mount_path = "/run/eia"
            read_only  = true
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
          name = "eia-key"
          empty_dir {
            medium     = "Memory"
            size_limit = "1Mi"
          }
        }
        volume {
          name = "tmp"
          empty_dir { size_limit = "64Mi" }
        }
      }
    }
  }

  wait_for_completion = true
  timeouts {
    create = "20m"
    update = "20m"
  }
}
