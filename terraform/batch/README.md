# Dummy backtest Batch infrastructure

Defines an independent VPC, two public subnets, a Fargate compute environment,
job queue, job definition, execution/job IAM roles, and CloudWatch logs. It uses
the existing ECR repository and backtest S3 bucket from `../app/`.

Each job requests one vCPU and 2 GiB of memory. The default compute capacity is
30 vCPUs, allowing up to 30 jobs at once. Jobs have a 30-minute attempt timeout
and at most two attempts.
There is no EKS cluster or NAT gateway in this configuration.

Publish the current repository image to ECR first. Then, from the repository
root with `AWS_PROFILE=commod` selected:

```sh
terraform -chdir=terraform/batch init
terraform -chdir=terraform/batch plan -out=batch.tfplan
terraform -chdir=terraform/batch apply batch.tfplan
```

Inspect `container_image` in the plan. The plan selects the latest ECR image and
pins its digest. Applying the configuration does not submit a job. Updating the
image creates a new job-definition revision while preserving previous revisions.

The [dummy run commands](../../backtests/natgas/README.md) submit jobs separately.
The job role can read/write `backtests/natgas/` artifacts in the dedicated S3
bucket. The execution role lets Fargate pull the image and deliver container logs.
Tasks have outbound connectivity and no inbound security-group rules.

In the AWS console, select **N. Virginia → AWS Batch** to inspect compute
environments, job queues, job definitions, and submitted jobs. Container logs
are in **CloudWatch → Log groups → /aws/batch/commod-dummy-backtests**.

For local validation, `terraform -chdir=terraform/batch test` uses a mocked
provider and makes no AWS calls. This directory has its own state, separate
from EKS, Dash, and the persistent application resources.
