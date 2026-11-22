# Project infrastructure

For start, shutdown, deployment, and credential commands, see the
[infrastructure command reference](../README.md).

Creates the private `commod` ECR repository in account `471112859197`, region
`us-east-1`, plus the GitHub identity provider and `commod-github-actions` upload
role, the `commod/eia/api_key` Secrets Manager secret, and a private, encrypted,
versioned S3 bucket for price snapshots and backtest artifacts. This directory has its
own state, separate from the administrator login managed by `../bootstrap/`.

Sign in using `aws login --profile commod --region us-east-1 --remote`, then run
from the repository root:

```sh
export AWS_PROFILE=commod
terraform -chdir=terraform/app init
uv run --frozen python terraform/run.py plan
```

Review the plan before running `uv run --frozen python terraform/run.py apply`.
The runner reads `EIA_API_KEY` from the local `.env` and passes it to Terraform
through a child-process environment variable. The input is sensitive and
ephemeral, and the secret uses `secret_string_wo`, so its value is omitted from
Terraform's saved plan and state. Increment `eia_api_key_version` when replacing
the stored key. The `eia_api_key_secret_arn` output identifies the stored secret.

After applying, `terraform -chdir=terraform/app output -raw ecr_repository_url`
gives the image destination.
The `backtest_storage_root` output gives the S3 root for
[dummy strategy runs](../../backtests/natgas/README.md).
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
