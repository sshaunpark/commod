# Dash on EKS

Terraform manages the AWS infrastructure in `terraform/eks/`. Dash releases use
`kubectl` and the YAML in `base/`. Kustomize, included in kubectl, fills in the
infrastructure settings and the selected image digest.

The deployment has three replicas on separate worker machines. Each downloads
the same SQLite snapshot and maintains its own cache. The initial scraper keeps
its database and raw files on the retained EBS disk.

## Existing Terraform deployments

Complete the [one-time ownership handoff](../../terraform/dash/README.md) before
the first kubectl deployment. This leaves the existing Kubernetes objects and
data in place. Fresh installations do not need the handoff.

## Deploy

From the repository root, after [creating the EKS infrastructure](../../terraform/README.md):

```sh
export AWS_PROFILE=commod
uv run --frozen python kubernetes/dash/deploy.py
```

The command selects the newest published ECR image and prints its exact digest.
It configures the EKS connection, applies Kubernetes storage and service accounts,
creates the seed Job if absent, and waits for the Job before deploying Dash.
An existing seed Job and its snapshot are reused on ordinary releases.
The command waits until the rollout finishes and prints the load balancer URL.
Access is restricted to the public IP configured in Terraform.

For an exact image, including a previous release:

```sh
uv run --frozen python kubernetes/dash/deploy.py --image ECR_URI@sha256:DIGEST
```

Replace the image argument with the full digest URI shown by the GitHub build
or ECR. The script reads Terraform outputs; it never runs Terraform plan/apply.
Generated overlays and manifests are available under ignored `tmp/dash/`.
The deployment commands are `kubectl apply` and `kubectl rollout status`.

## Inspect

```sh
kubectl --namespace commod get deployments,pods,jobs,services,pvc
kubectl --namespace commod logs deployment/dash --container dash --tail=50
kubectl --namespace commod rollout history deployment/dash
```

`kubectl --namespace commod port-forward service/dash 8050:8050` also provides
local access at http://127.0.0.1:8050 while that command is running.

## Roll back

```sh
kubectl --namespace commod rollout undo deployment/dash
kubectl --namespace commod rollout status deployment/dash --timeout=10m
```

This restores the previous pod configuration, including its image and database
snapshot reference, which are stored directly in each Deployment revision.
Terraform will not overwrite the rollback. A subsequent deploy selects its image
again; pass `--image` to keep a specific version.

## Restart or change replicas

Restart the current image:

```sh
kubectl --namespace commod rollout restart deployment/dash
kubectl --namespace commod rollout status deployment/dash --timeout=10m
```

Set `spec.replicas` in `base/dash/deployment.yaml` and `spec.minAvailable` in
`base/dash/disruption-budget.yaml`, then deploy. Hard pod anti-affinity requires
at least as many worker machines as replicas. Machine capacity remains a
Terraform infrastructure setting in `terraform/eks/cluster.tf`.

## Refresh storage data

```sh
uv run --frozen python kubernetes/dash/deploy.py --refresh-data
```

This replaces the one-time seed Job, waits for its scrape and snapshot upload,
then rolls Dash onto that immutable snapshot. The Job reads the EIA key directly
from Secrets Manager; its value is not written into manifests or ConfigMaps.
There is no recurring scraper schedule.

## Preview without deploying

Get the existing seed Job UID with
`kubectl --namespace commod get job storage-seed -o jsonpath='{.metadata.uid}'`.
Supply that value and the chosen image:

```sh
uv run --frozen python kubernetes/dash/deploy.py --render-only \
  --snapshot-id JOB_UID --image ECR_URI@sha256:DIGEST
```

This only writes local YAML. It does not configure kubeconfig or apply resources.

## Stop

```sh
kubectl --namespace commod delete deployment/dash job/storage-seed --ignore-not-found --cascade=foreground
```

The PVC and EBS data remain. Run `deploy.py` to start again. Stopping pods leaves
the EKS cluster, machines, and load balancer billing; follow the
[infrastructure shutdown commands](../../terraform/README.md#shut-down-eks-while-keeping-the-data)
to remove those as well.
