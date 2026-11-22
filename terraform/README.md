# Infrastructure commands

Run commands from the repository root in Linux. Terraform runs manually;
GitHub Actions tests/builds images and publishes them to ECR on `master`.
Publishing an image does not deploy it.

| Directory | Manages |
| --- | --- |
| `bootstrap/` | Administrator IAM login; [setup](bootstrap/README.md) |
| `app/` | ECR, GitHub upload role, EIA secret, and backtest S3 bucket; [setup](app/README.md) |
| `eks/` | Network, EKS cluster, one worker, EBS disk, and pod permissions |
| `dash/` | Kubernetes storage, initial scrape job, and Dash deployment |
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

## Start or restart EKS and Dash

Use this sequence for initial deployment or after a shutdown. Apply EKS first;
the Dash configuration needs an existing cluster. The original local state lets
Terraform reuse the retained EBS disk. These configurations do not need `.env`.

```sh
export TF_VAR_admin_cidr="$(curl -fsSL https://checkip.amazonaws.com)/32"
terraform -chdir=terraform/eks init
terraform -chdir=terraform/eks plan -out=eks.tfplan
terraform -chdir=terraform/eks apply eks.tfplan
```

After EKS finishes:

```sh
terraform -chdir=terraform/dash init
terraform -chdir=terraform/dash plan -out=dash.tfplan
terraform -chdir=terraform/dash apply dash.tfplan
```

The plan selects the most recently published ECR image and pins its digest.
The `storage-seed` Job reads the key from Secrets Manager and runs one scrape
before Dash starts. It preserves existing database revisions and raw files on
EBS; it does not upload local `storage/`. It runs when created or replaced,
including when the selected image changes. There is no recurring scrape schedule.

## Open Dash locally

With Linux `kubectl` installed for the cluster's Kubernetes version:

```sh
aws eks update-kubeconfig --profile commod --region us-east-1 --name commod
kubectl --namespace commod port-forward service/dash 8050:8050
```

Open `http://127.0.0.1:8050/`. Port forwarding must remain running. Ending it
closes local access; Dash, the worker, and the cluster continue running and billing.
The service is internal; no public load balancer is provisioned.

## Deploy a newer image

Once the GitHub pipeline has published the image to ECR:

```sh
terraform -chdir=terraform/dash plan -out=dash.tfplan
terraform -chdir=terraform/dash apply dash.tfplan
```

Inspect `deployed_image` in the plan to check the selected digest. An image change
replaces the seed Job and updates Dash. The EBS disk is retained. If EKS is shut
down, use the full start/restart sequence instead.

## Recreate Dash

To replace the Dash deployment without recreating the cluster or storage:

```sh
terraform -chdir=terraform/dash plan -replace=kubernetes_deployment_v1.dash -out=dash.tfplan
terraform -chdir=terraform/dash apply dash.tfplan
```

This plan also checks for a newer ECR image, as any Dash plan does.

## Run the scraper again

With the cluster running, replace the completed one-time Job:

```sh
terraform -chdir=terraform/dash plan -replace=kubernetes_job_v1.seed -out=dash.tfplan
terraform -chdir=terraform/dash apply dash.tfplan
```

The Job reads the current secret and updates the database on EBS. Inspect its
result with `kubectl --namespace commod get jobs,pods`.

## Shut down EKS while keeping the data

```sh
uv run --frozen python terraform/shutdown.py plan
uv run --frozen python terraform/shutdown.py apply
```

The helper plans deletion of the Kubernetes resources first, followed by the
cluster, worker, and related networking/IAM/logging resources. It excludes the
application EBS disk and rejects plans containing disk deletion, creation, or
updates. Plans are saved under ignored `tmp/terraform-shutdown/` for review and
are applied only by the second command. If an operation fails, generate fresh
plans from the remaining state before retrying.

The Kubernetes volume objects have deletion protection. While planning, the
helper temporarily relaxes those two guards and restores the source file in a
`finally` block. Their reclaim policy stays `Retain`; the AWS disk's own deletion
protection is never changed. Terraform definitions remain ready for the next start.
Do not run another Terraform command concurrently with the shutdown helper.

The worker's 20 GiB boot disk is deleted with the worker. The 10 GiB data disk,
ECR images, API secret, and administrator login remain. Storage and Secrets
Manager charges continue. Shutdown does not delete the database or create a backup.
An ordinary `terraform destroy` is blocked by the storage protections.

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
| EC2 → Instances | The `commod-eks-worker` machine |
| EC2 → Elastic Block Store → Volumes | Encrypted 10 GiB `commod-storage`; `In-use` while mounted, `Available` after shutdown |

After shutdown, the cluster is absent and the worker is terminated. The data disk
remains. The configuration uses one `t3.medium` worker and one Dash replica in one
availability zone; replacements can interrupt service. EKS standard support is
$0.10/hour plus worker, disk, public IPv4, and logging charges.
[AWS EKS pricing](https://aws.amazon.com/eks/pricing/).

## Validate changes

```sh
terraform -chdir=terraform/eks validate
terraform -chdir=terraform/dash validate
terraform -chdir=terraform/dash test
```

Initialize providers first if needed. The workload tests use mock providers and
do not contact a cluster. Run `uv run --frozen pytest` for the Python tests,
including the Terraform helper tests.
