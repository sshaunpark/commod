terraform {
  required_version = ">= 1.17, < 2.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region              = var.aws_region
  allowed_account_ids = [var.aws_account_id]

  default_tags {
    tags = {
      Project   = var.project_name
      ManagedBy = "Terraform"
    }
  }
}

locals {
  name         = "${var.project_name}-dummy-backtests"
  storage_root = "s3://${data.aws_s3_bucket.backtests.id}"
  image        = "${data.aws_ecr_repository.commod.repository_url}@${data.aws_ecr_image.commod.image_digest}"
  zones        = slice(sort(data.aws_availability_zones.available.names), 0, 2)
  task_trust = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

data "aws_ecr_repository" "commod" {
  name = var.project_name
}

data "aws_ecr_image" "commod" {
  repository_name = data.aws_ecr_repository.commod.name
  most_recent     = true
}

data "aws_s3_bucket" "backtests" {
  bucket = "${var.project_name}-${var.aws_account_id}-${var.aws_region}-backtests"
}

data "aws_availability_zones" "available" {
  state = "available"
  filter {
    name   = "zone-type"
    values = ["availability-zone"]
  }
}

# Independent of EKS. Public task addresses provide outbound access without NAT.
resource "aws_vpc" "batch" {
  cidr_block           = "10.43.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
}

resource "aws_internet_gateway" "batch" {
  vpc_id = aws_vpc.batch.id
}

resource "aws_subnet" "public" {
  count             = 2
  vpc_id            = aws_vpc.batch.id
  cidr_block        = cidrsubnet(aws_vpc.batch.cidr_block, 8, count.index)
  availability_zone = local.zones[count.index]
  tags              = { Name = "${local.name}-${local.zones[count.index]}" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.batch.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.batch.id
  }
}

resource "aws_route_table_association" "public" {
  count          = 2
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

resource "aws_security_group" "jobs" {
  name_prefix = "${local.name}-"
  description = "Outbound access for dummy Batch jobs; no inbound rules."
  vpc_id      = aws_vpc.batch.id
}

resource "aws_vpc_security_group_egress_rule" "jobs" {
  security_group_id = aws_security_group.jobs.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

resource "aws_iam_role" "execution" {
  name               = "${local.name}-execution"
  assume_role_policy = local.task_trust
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role" "job" {
  name               = "${local.name}-job"
  assume_role_policy = local.task_trust
}

resource "aws_iam_role_policy" "artifacts" {
  name = "backtest-artifacts"
  role = aws_iam_role.job.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:ListBucket"], Resource = data.aws_s3_bucket.backtests.arn },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${data.aws_s3_bucket.backtests.arn}/backtests/natgas/*"
      }
    ]
  })
}

resource "aws_cloudwatch_log_group" "jobs" {
  name              = "/aws/batch/${local.name}"
  retention_in_days = 7
}

resource "aws_batch_compute_environment" "dummy" {
  name  = local.name
  type  = "MANAGED"
  state = "ENABLED"

  compute_resources {
    type               = "FARGATE"
    max_vcpus          = var.max_vcpus
    subnets            = aws_subnet.public[*].id
    security_group_ids = [aws_security_group.jobs.id]
  }

  depends_on = [aws_route_table_association.public, aws_vpc_security_group_egress_rule.jobs]
}

resource "aws_batch_job_queue" "dummy" {
  name     = local.name
  state    = "ENABLED"
  priority = 1

  compute_environment_order {
    order               = 1
    compute_environment = aws_batch_compute_environment.dummy.arn
  }
}

resource "aws_batch_job_definition" "dummy" {
  name                       = local.name
  type                       = "container"
  platform_capabilities      = ["FARGATE"]
  parameters                 = { run_id = "UNSET" }
  deregister_on_new_revision = false

  container_properties = jsonencode({
    image            = local.image
    command          = ["python", "-m", "backtests.natgas.batch", "worker", "--run-id", "Ref::run_id"]
    executionRoleArn = aws_iam_role.execution.arn
    jobRoleArn       = aws_iam_role.job.arn
    resourceRequirements = [
      { type = "VCPU", value = "1" },
      { type = "MEMORY", value = "2048" }
    ]
    environment = [
      { name = "COMMOD_STORAGE_ROOT", value = local.storage_root },
      { name = "OMP_NUM_THREADS", value = "1" },
      { name = "OPENBLAS_NUM_THREADS", value = "1" },
      { name = "MKL_NUM_THREADS", value = "1" }
    ]
    networkConfiguration         = { assignPublicIp = "ENABLED" }
    fargatePlatformConfiguration = { platformVersion = "LATEST" }
    runtimePlatform              = { cpuArchitecture = "X86_64", operatingSystemFamily = "LINUX" }
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.jobs.name
        awslogs-region        = var.aws_region
        awslogs-stream-prefix = "dummy"
      }
    }
  })

  retry_strategy {
    attempts = 2
  }

  timeout {
    attempt_duration_seconds = 1800
  }

  depends_on = [aws_iam_role_policy_attachment.execution, aws_iam_role_policy.artifacts]
}
