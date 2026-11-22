# One-time handoff to kubectl

Dash is now managed by [Kubernetes manifests](../../kubernetes/dash/README.md).
This directory only retires the previous Terraform ownership. It does not
create, update, or delete Kubernetes objects.

If you used the old Dash Terraform configuration, run from the repository root:

```sh
terraform -chdir=terraform/dash init
terraform -chdir=terraform/dash plan -refresh=false -out=handoff.tfplan
terraform -chdir=terraform/dash apply handoff.tfplan
```

Check that the plan says the objects will **no longer be managed by Terraform,
but will not be destroyed**. All nine removal blocks have `destroy = false`.
`-refresh=false` avoids the Kubernetes provider's incomplete deployment identity
from the previous failed rollout; this handoff only changes local Terraform state.
Retain the state backup. Discard any previously saved Dash deployment plans.

After this one-time step, use `kubernetes/dash/deploy.py` for deployments.
There is no need to run this stack for later releases or a newly created cluster.
