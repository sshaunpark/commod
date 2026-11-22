mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
  mock_data "aws_ecr_repository" {
    defaults = { repository_url = "471112859197.dkr.ecr.us-east-1.amazonaws.com/commod" }
  }
  mock_data "aws_ecr_image" {
    defaults = { image_digest = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" }
  }
  mock_data "aws_s3_bucket" {
    defaults = {
      id  = "commod-471112859197-us-east-1-backtests"
      arn = "arn:aws:s3:::commod-471112859197-us-east-1-backtests"
    }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::471112859197:role/test-only" }
  }
  mock_resource "aws_batch_compute_environment" {
    defaults = { arn = "arn:aws:batch:us-east-1:471112859197:compute-environment/commod-dummy-backtests" }
  }
}

run "dummy_job_plan" {
  command = apply

  assert {
    condition = (
      aws_batch_compute_environment.dummy.compute_resources[0].type == "FARGATE"
      && aws_batch_compute_environment.dummy.compute_resources[0].max_vcpus == 30
    )
    error_message = "Default Batch compute must use Fargate with 30 vCPUs of capacity."
  }

  assert {
    condition = (
      endswith(jsondecode(aws_batch_job_definition.dummy.container_properties).image,
      "@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
      && jsondecode(aws_batch_job_definition.dummy.container_properties).command[3] == "worker"
      && jsondecode(aws_batch_job_definition.dummy.container_properties).command[5] == "Ref::run_id"
      && !aws_batch_job_definition.dummy.deregister_on_new_revision
    )
    error_message = "Each child must run the dummy worker using a pinned image and the submitted run ID."
  }

  assert {
    condition = (
      jsondecode(aws_batch_job_definition.dummy.container_properties).resourceRequirements[0].value == "1"
      && jsondecode(aws_batch_job_definition.dummy.container_properties).resourceRequirements[1].value == "2048"
      && aws_batch_job_definition.dummy.timeout[0].attempt_duration_seconds == 1800
    )
    error_message = "Dummy jobs must request one vCPU, 2 GiB, and a 30-minute attempt timeout."
  }

  assert {
    condition = (
      toset(jsondecode(aws_iam_role_policy.artifacts.policy).Statement[1].Action)
      == toset(["s3:GetObject", "s3:PutObject"])
      && jsondecode(aws_iam_role_policy.artifacts.policy).Statement[1].Resource
      == "arn:aws:s3:::commod-471112859197-us-east-1-backtests/backtests/natgas/*"
    )
    error_message = "Jobs must read and write only their backtest artifact prefix."
  }
}
