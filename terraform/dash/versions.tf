terraform {
  required_version = ">= 1.17, < 2.0"

  required_providers {
    # Retained only to read the old state during the ownership handoff.
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.38"
    }
  }
}
