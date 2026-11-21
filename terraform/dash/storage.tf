resource "kubernetes_persistent_volume_v1" "storage" {
  metadata {
    name = "${local.infrastructure.project_name}-storage"
  }

  spec {
    capacity                         = { storage = "${local.infrastructure.storage_size_gib}Gi" }
    access_modes                     = ["ReadWriteOnce"]
    volume_mode                      = "Filesystem"
    storage_class_name               = ""
    persistent_volume_reclaim_policy = "Retain"

    claim_ref {
      name      = "storage"
      namespace = kubernetes_namespace_v1.commod.metadata[0].name
    }

    persistent_volume_source {
      csi {
        driver        = "ebs.csi.aws.com"
        volume_handle = local.infrastructure.storage_volume_id
        fs_type       = "ext4"
      }
    }

    node_affinity {
      required {
        node_selector_term {
          match_expressions {
            key      = "topology.kubernetes.io/zone"
            operator = "In"
            values   = [local.infrastructure.storage_zone]
          }
        }
      }
    }
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "kubernetes_persistent_volume_claim_v1" "storage" {
  metadata {
    name      = "storage"
    namespace = kubernetes_namespace_v1.commod.metadata[0].name
  }

  spec {
    access_modes       = ["ReadWriteOnce"]
    volume_name        = kubernetes_persistent_volume_v1.storage.metadata[0].name
    storage_class_name = ""

    resources {
      requests = { storage = "${local.infrastructure.storage_size_gib}Gi" }
    }
  }

  lifecycle {
    prevent_destroy = true
  }
}
