# Infrastructure

All configurations are run manually. GitHub Actions publishes images to ECR;
it does not run Terraform or deploy Dash.

| Directory | Manages |
| --- | --- |
| `bootstrap/` | Administrator IAM login |
| `app/` | ECR, GitHub upload role, and EIA secret |
| `eks/` | Network, EKS cluster, one worker, EBS disk, and pod permissions |
| `dash/` | Kubernetes storage, initial scrape job, and Dash deployment |

Each directory has separate local state. Keep those state files; they are ignored
by Git. Apply `eks/` before `dash/`, because the Kubernetes provider needs an
existing cluster. Both use the existing `commod` AWS profile.
These two configurations need no local `.env`; the initialization job retrieves
the existing secret inside EKS.

## EKS and disk

From the repository root:

```sh
export AWS_PROFILE=commod
export TF_VAR_admin_cidr="$(curl -fsSL https://checkip.amazonaws.com)/32"
terraform -chdir=terraform/eks init
terraform -chdir=terraform/eks plan -out=eks.tfplan
terraform -chdir=terraform/eks apply eks.tfplan
```

The public Kubernetes API accepts connections only from that IPv4 address.
Workers use the private API endpoint. If your public address changes, repeat the
export and generate/apply a new EKS plan before accessing Kubernetes.

The `commod` cluster uses Kubernetes 1.37 and one `t3.medium` managed worker.
Two public subnets provide outbound internet access without a NAT gateway.
The worker has no SSH access or public Dash port. The worker and encrypted
10 GiB `gp3` disk stay in one availability zone. This configuration has one worker
and one Dash replica; replacements can interrupt service.

EKS standard support costs $0.10/hour for the cluster, plus EC2, EBS, public IPv4,
and logging charges. Resources remain billable while provisioned.
[AWS EKS pricing](https://aws.amazon.com/eks/pricing/).

## Dash

After the EKS apply completes, with the same `AWS_PROFILE`:

```sh
terraform -chdir=terraform/dash init
terraform -chdir=terraform/dash plan -out=dash.tfplan
terraform -chdir=terraform/dash apply dash.tfplan
```

The plan selects the most recently published ECR image and pins its digest.
An initial Kubernetes Job reads the EIA key using EKS Pod Identity and performs
one scrape into the EBS volume. The key is passed between its containers through
memory-backed temporary storage; Terraform never reads its value. The job can
retry a failed scrape and preserves any existing database revision history.
It runs when created or replaced, including when the selected image changes.
No recurring scraper schedule is created.

Dash starts after that job succeeds. SQLite and raw files use `/app/storage` on
EBS. Dash's cache uses disposable local storage and is rebuilt on startup.
The Dash service account has no Secrets Manager permission. The EBS disk and
Kubernetes volume/claim have destruction protection; the volume reclaim policy
is `Retain`. This does not create backups. Destroy protection must be deliberately
removed before deleting the storage; retain state until cleanup is complete.

Dash is available inside the cluster through `service/dash` on port 8050.
To open it locally, install a matching Linux `kubectl`, then run:

```sh
aws eks update-kubeconfig --region us-east-1 --name commod
kubectl --namespace commod port-forward service/dash 8050:8050
```

Open `http://127.0.0.1:8050/`. Port forwarding provides access while that command
runs. No public load balancer is provisioned.

## Inspect in AWS

Sign in as `commod-admin` and choose **US East (N. Virginia)** (`us-east-1`).

- **Amazon EKS → Clusters → commod**: cluster status; **Compute** shows the worker;
  **Add-ons** includes `aws-ebs-csi-driver` and `eks-pod-identity-agent`.
- In that cluster, **Resources**: choose namespace `commod` to find the `dash`
  deployment and pod, the completed `storage-seed` job, and the `storage` claim.
- **EC2 → Elastic Block Store → Volumes**: filter `tag:Name = commod-storage`.
  It is encrypted, 10 GiB, and becomes **In-use** after the first workload mounts it.

The initial job downloads data from EIA; it does not upload local `storage/`.

Run `terraform -chdir=terraform/dash test` for the workload plan tests. They use
mock providers and do not create AWS resources or contact a cluster.
