mock_provider "aws" {
  mock_data "aws_eks_cluster" {
    defaults = {
      endpoint              = "https://example.invalid"
      certificate_authority = [{ data = "dGVzdC1jYQ==" }]
    }
  }
  mock_data "aws_ecr_repository" {
    defaults = { repository_url = "471112859197.dkr.ecr.us-east-1.amazonaws.com/commod" }
  }
  mock_data "aws_ecr_image" {
    defaults = { image_digest = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" }
  }
}

mock_provider "kubernetes" {}

override_data {
  target = data.terraform_remote_state.eks
  values = {
    outputs = {
      cluster_name           = "commod"
      aws_region             = "us-east-1"
      aws_account_id         = "471112859197"
      project_name           = "commod"
      namespace              = "commod"
      seed_service_account   = "commod-storage-seed"
      backtest_storage_root  = "s3://commod-471112859197-us-east-1-backtests"
      eia_api_key_secret_arn = "arn:aws:secretsmanager:us-east-1:471112859197:secret:commod/eia/api_key-example"
      storage_volume_id      = "vol-0123456789abcdef0"
      storage_size_gib       = 10
      storage_zone           = "us-east-1a"
    }
  }
}

run "workload_plan" {
  command = plan

  assert {
    condition = (
      kubernetes_job_v1.seed.spec[0].template[0].spec[0].service_account_name
      != kubernetes_deployment_v1.dash.spec[0].template[0].spec[0].service_account_name
    )
    error_message = "The seed job and Dash must use distinct identities."
  }

  assert {
    condition = (
      kubernetes_job_v1.seed.spec[0].template[0].spec[0].container[0].image
      == kubernetes_deployment_v1.dash.spec[0].template[0].spec[0].container[0].image
      && endswith(local.image, "@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    )
    error_message = "The seed job and Dash must use the same immutable application image."
  }

  assert {
    condition = (
      kubernetes_job_v1.seed.spec[0].template[0].spec[0].volume[0].persistent_volume_claim[0].claim_name
      == kubernetes_deployment_v1.dash.spec[0].template[0].spec[0].volume[0].persistent_volume_claim[0].claim_name
    )
    error_message = "The writer and reader must use the same database volume."
  }
}
