# Project infrastructure

Creates the private `commod` ECR repository in account `471112859197`, region
`us-east-1`, plus the GitHub identity provider and `commod-github-actions` upload
role. This directory has its own state, separate from the administrator login
managed by `../bootstrap/`.

Sign in using `aws login --profile commod --region us-east-1 --remote`, then run
from this directory:

```sh
export AWS_PROFILE=commod
terraform init
terraform plan
```

Review the plan before running `terraform apply`. After applying,
`terraform output -raw ecr_repository_url` gives the image destination.
`github_actions.tf` trusts only the exact `sshaunpark/commod` repository identity
on `master`, including GitHub's immutable owner and repository IDs. The role can
authenticate to ECR and upload/read images in the `commod` repository. It cannot
create infrastructure or access the scraper's API key.

The workflow requests fresh one-hour AWS role credentials through OIDC on pushes
to `master`, including PR merges. After its tests, build, and server configuration
check pass, it uploads the same checked image. PRs perform validation without an
AWS upload. No AWS password or long-term access key is stored in GitHub.

Image tags include the commit SHA, workflow run ID, and attempt number so reruns
also have unique tags. The published image URI appears in the workflow summary.
Image tags are immutable. Images use
AES256 encryption and are scanned on push. Terraform refuses to delete this
repository while it contains images (`force_delete = false`).

Keep state files private and outside Git; commit `.terraform.lock.hcl`.
