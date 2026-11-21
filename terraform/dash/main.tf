# Apply ../eks first. Separate state lets this provider connect to a real cluster.
data "terraform_remote_state" "eks" {
  backend = "local"
  config  = { path = "${path.module}/../eks/terraform.tfstate" }
}

locals {
  infrastructure = data.terraform_remote_state.eks.outputs
  namespace      = local.infrastructure.namespace
  # Pin the most recently published image by digest when the plan is generated.
  image = "${data.aws_ecr_repository.commod.repository_url}@${data.aws_ecr_image.commod.image_digest}"
}

provider "aws" {
  region              = local.infrastructure.aws_region
  allowed_account_ids = [local.infrastructure.aws_account_id]
}

data "aws_eks_cluster" "commod" {
  name = local.infrastructure.cluster_name
}

provider "kubernetes" {
  host                   = data.aws_eks_cluster.commod.endpoint
  cluster_ca_certificate = base64decode(data.aws_eks_cluster.commod.certificate_authority[0].data)

  exec {
    api_version = "client.authentication.k8s.io/v1beta1"
    command     = "aws"
    args = [
      "eks", "get-token", "--cluster-name", local.infrastructure.cluster_name,
      "--region", local.infrastructure.aws_region,
    ]
  }
}

data "aws_ecr_repository" "commod" {
  name = local.infrastructure.project_name
}

data "aws_ecr_image" "commod" {
  repository_name = data.aws_ecr_repository.commod.name
  most_recent     = true
}

resource "kubernetes_namespace_v1" "commod" {
  metadata {
    name = local.namespace
  }
}
