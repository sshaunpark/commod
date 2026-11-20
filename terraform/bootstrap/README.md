# Initial AWS login

Creates the `commod-admin` IAM user, a console login, and an attachment to AWS's
`AdministratorAccess` policy in account `471112859197`. This user has broad
administrator permissions for interactive Terraform work in this AWS account.
GitHub Actions will use a separate role when image publishing is added.

Authenticate with `aws login --profile commod-bootstrap --region us-east-1 --remote`
before using this configuration. It reads that local profile; no credentials are
stored in the Terraform source. IAM users are global; the project region defaults
to `us-east-1`.

From this directory:

```sh
terraform init
terraform validate
terraform plan
```

Review the plan before running `terraform apply`. After applying, read the username
and sign-in URL with `terraform output`. Retrieve the initial password locally with
`terraform output -raw initial_password` and change it at first sign-in. That is an
authentication step; infrastructure changes remain managed by Terraform.

The generated initial password is stored in local `terraform.tfstate`, even though
the normal output hides it. State files, saved plans, variable files, and downloaded
providers are ignored by Git. Keep state private and retain it so Terraform can
manage these resources. Commit `.terraform.lock.hcl` to pin the provider version.
