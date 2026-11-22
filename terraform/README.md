# Infrastructure commands

Run commands from the repository root in Linux. Terraform runs manually;
GitHub Actions tests/builds images and publishes them to ECR on `master`.
Publishing an image does not deploy it.

| Directory | Manages |
| --- | --- |
| `bootstrap/` | Administrator IAM login; [setup](bootstrap/README.md) |
| `app/` | ECR, GitHub upload role, EIA secret, and backtest S3 bucket; [setup](app/README.md) |
| `eks/` | Network, EKS cluster, three workers, EBS disk, load balancer, and pod permissions |
| `dash/` | One-time retirement of the previous Dash Terraform state; [handoff](dash/README.md) |
| `batch/` | Fargate compute, queue, job definition, networking, and IAM for dummy backtests; [commands](batch/README.md) |

Each directory has separate local state. Retain and back up those state files;
Git ignores them. Saved plans are also ignored. Generate a fresh plan for each
operation and inspect it before applying it.

## AWS session

Select the profile and check whether its credentials work:

```sh
export AWS_PROFILE=commod
aws sts get-caller-identity --no-cli-pager
```

If the credentials have expired:

```sh
aws login --profile commod --region us-east-1 --remote
```

## Backtest storage

The `app/` configuration defines the private, encrypted, versioned S3 bucket for
price snapshots and backtest artifacts. Create it using the existing app state:

```sh
terraform -chdir=terraform/app init
uv run --frozen python terraform/run.py plan -out=app.tfplan
uv run --frozen python terraform/run.py apply app.tfplan
```

Select the AWS profile as shown above before running these commands. The runner
supplies the existing EIA secret input from `.env`. Inspect the plan before apply;
these storage changes add four S3 resources. The `backtest_storage_root` output
gives the S3 URI used by the [dummy run commands](../backtests/natgas/README.md).
Terraform does not upload prices or run strategies.

To inspect the bucket in the AWS console, open **S3 → Buckets →
commod-471112859197-us-east-1-backtests**. **Objects** shows uploaded run files;
**Permissions** shows blocked public access; **Properties** shows encryption and
versioning. A newly created bucket has no run files until a run writes them.

## Dummy backtests on Batch

The [Batch configuration](batch/README.md) is independent of EKS and uses the
existing ECR image repository and backtest S3 bucket. Publish the current image,
then initialize, plan, and apply `terraform/batch/` as documented there. These
Terraform commands create infrastructure; submitting a dummy run is a separate
[runner command](../backtests/natgas/README.md).

## Start or restart EKS

Apply infrastructure first. The original local state lets Terraform reuse the
retained EBS disk. This configuration does not need `.env`.

```sh
export TF_VAR_admin_cidr="$(curl -fsSL https://checkip.amazonaws.com)/32"
terraform -chdir=terraform/eks init
terraform -chdir=terraform/eks plan -out=eks.tfplan
terraform -chdir=terraform/eks apply eks.tfplan
```

This creates the AWS infrastructure, including the load balancer. It does not
start Dash or run a scraper.

## Deploy and operate Dash

Use the [Kubernetes deployment commands](../kubernetes/dash/README.md) after EKS
finishes. Existing installations first need the [one-time state handoff](dash/README.md).

```sh
uv run --frozen python kubernetes/dash/deploy.py
```

Releases, restarts, rollbacks, and scraper Jobs use kubectl. The deploy helper
reads infrastructure outputs and pins an ECR image digest. GitHub Actions still
only builds and publishes images; deployment remains a separate command.

## Shut down EKS while keeping the data

Stop the application first, then plan and remove its AWS infrastructure:

```sh
kubectl --namespace commod delete deployment/dash job/storage-seed --ignore-not-found --cascade=foreground
uv run --frozen python terraform/shutdown.py plan
uv run --frozen python terraform/shutdown.py apply
```

The helper manages only AWS infrastructure. It removes the cluster, workers,
load balancer, and related networking/IAM/logging resources while retaining the
application EBS disk. It rejects plans containing disk deletion, creation, or
updates. Review the plan before running the apply command. Plans are saved under
ignored `tmp/terraform-shutdown/`. After an interrupted shutdown, generate a
fresh plan before retrying. Complete the ownership handoff first if the old
Dash Terraform state still manages Kubernetes resources.

The Kubernetes PV reclaim policy is `Retain`; deleting the cluster does not
delete the application disk. Worker boot disks are deleted with their machines.
ECR images, the S3 bucket, API secret, and administrator login remain. Storage
and Secrets Manager charges continue. Terraform definitions remain ready for
the next start. An ordinary `terraform destroy` is blocked by EBS protection.

## Update the EIA key

Update `EIA_API_KEY` in the ignored local `.env`, and increment the default
`eia_api_key_version` in `app/variables.tf`. Then run:

```sh
uv run --frozen python terraform/run.py plan -out=app.tfplan
uv run --frozen python terraform/run.py apply app.tfplan
```

The helper supplies the key privately; Terraform's ephemeral input and write-only
secret attribute omit its value from saved plans and state. The next scraper Job
reads the new secret. Dash itself does not need the key.

## Public IP changed

If Kubernetes commands cannot connect after your public IP changes, update the
cluster API's allowed address while the cluster is running:

```sh
export TF_VAR_admin_cidr="$(curl -fsSL https://checkip.amazonaws.com)/32"
terraform -chdir=terraform/eks plan -out=eks.tfplan
terraform -chdir=terraform/eks apply eks.tfplan
```

## Inspect resources

```sh
terraform -chdir=terraform/eks output
kubectl --namespace commod get deployments,pods,jobs,services,pvc
```

The output command reads local state; Kubernetes commands require a running
cluster. After a targeted shutdown, some saved outputs can describe the former
cluster; inspect AWS to confirm whether it exists.

In the AWS console, select **N. Virginia (`us-east-1`)**:

| Location | What to check |
| --- | --- |
| EKS → Clusters → commod | Cluster status, Compute, Add-ons, and Resources in namespace `commod` |
| EC2 → Instances | Three `commod-eks-worker` machines |
| EC2 → Load Balancers | `commod-dash` and its DNS name |
| EC2 → Elastic Block Store → Volumes | Encrypted 10 GiB `commod-storage`; `In-use` while mounted, `Available` after shutdown |

After shutdown, the cluster and load balancer are absent and the workers are
terminated. The data disk remains. The current configuration places three
`t3.medium` workers and their Dash replicas in one availability zone; it does
not protect against an availability-zone outage.

## Validate changes

```sh
terraform -chdir=terraform/eks validate
uv run --frozen pytest
```

Initialize providers first if needed. Python tests cover deployment rendering,
Job reuse, rollout failure handling, and infrastructure shutdown without making
AWS changes.
