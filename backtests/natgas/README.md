# Dummy natural gas strategy runs

Generate dummy portfolios and calculate their historical P&L and returns:

```sh
uv run --frozen python -m backtests.natgas.run_dummy --executor local --num-strategies 10
```

The default window is January 2019 through December 2023, with initial holdings
on December 31, 2018 and $100 million starting capital per strategy. The local
launcher uses `ProcessPoolExecutor` with four workers. Each process handles one
strategy at a time and writes its own files. Omitting `--num-strategies` uses
`NUM_DUMMY_STRATEGIES` (currently four). Use `--strategy-index 0` for a single run.

```text
storage/backtests/natgas/
  prices/<snapshot_id>.parquet
  runs/<run_id>/
    run.json
    dummy_00001/
      parameters.json
      dummy_portfolios.parquet
      daily_returns.parquet
      result.json
```

Price snapshots are named by their SHA-256 checksum and reused across runs.
`run.json` records the input, date bounds, settings, runtime versions, Git commit,
and selected container image. `parameters.json` records the resolved dummy
configuration, seed, and actual executing image. `result.json` is written after the
outputs finish and records their checksums.

Portfolios contain daily closing **targets**, with `trade_date`, `contract`, and
`position`. Returns use prior holdings and are calculated as daily P&L divided
by previous closing NAV. The `nav` column is total net asset value in dollars:
starting capital plus cumulative P&L. Each NG lot has a 10,000 MMBtu multiplier. There are
no trading costs, margin constraints, or collateral interest in this calculation.

NG1 prices value prior NG2 holdings across monthly rolls; dummy targets remain
NG2, NG3, and NG4. If a needed price is missing, the backtest retains prior
positions, carries the last marks, and defers the rebalance. When quotes resume,
P&L includes the accumulated price movement. The returns file contains
`trade_date`, `pnl`, `daily_return`, and `nav`.

Continue an existing run using its saved inputs and settings:

```sh
uv run --frozen python -m backtests.natgas.run_dummy --run-id "<run_id>" --strategy-index 0
```

Use `--repeat-run "<run_id>"` instead to create a new run with the saved inputs
and settings and recalculate its outputs.

Completed jobs are checked and reused. Container jobs require the recorded image.
Local Python runs record `container_image: null`, the Git commit, and whether the
working tree has changes; they use the current working tree on a repeat run.
Use `--help` for workload and date overrides when creating a new run.

For a local Docker run, build the image, resolve its exact ID, and launch that ID:

```sh
docker build -t commod:local .
commod_image="$(docker image inspect commod:local --format '{{.Id}}')"
docker run --rm --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$(pwd)/storage,target=/app/storage" \
  --env COMMOD_CONTAINER_IMAGE="$commod_image" \
  "$commod_image" python -m backtests.natgas.run_dummy --strategy-index 0
```

Published ECR images use a full `repository@sha256:...` reference; the GitHub
workflow prints it after publishing. Retain the image to repeat its runs. On
AWS Batch's ECS compute environments, the runner reads the executing image's
digest directly from the ECS container metadata endpoint. A controller can use
`--prepare-only --container-image "<repository>@sha256:<digest>"` to prepare a run
for that image before submitting its jobs.

After publishing the current image and applying the [Batch Terraform](../../terraform/batch/README.md),
the following command submits a Batch run:

```sh
uv run --frozen python -m backtests.natgas.run_dummy --executor batch --num-strategies 10
```

Select the `commod` AWS profile first. The launcher reads the latest active
`commod-dummy-backtests` job definition, pins its revision and image, and uses its
S3 storage root. It stages one price snapshot and manifest, then submits one
array job. Each child runs one strategy, selected by its array index. A single
strategy uses an ordinary Batch job. The command returns a job ID immediately;
the saved `batch.json` receipt identifies the submission.

`--executor batch --prepare-only` stages inputs without submitting a job.
`--executor batch --run-id "<run_id>"` submits an already prepared run and reuses
an existing submission receipt. Use `--batch-job-definition` with the recorded
revision ARN when repeating an older run; `--batch-job-queue` selects another
queue. Job-definition revisions are retained, and images must remain in ECR.

To use S3, create the bucket with the [Terraform commands](../../terraform/README.md#backtest-storage),
select the `commod` AWS profile, and pass its output as the storage root:

```sh
uv run --frozen python -m backtests.natgas.run_dummy --strategy-index 0 \
  --storage-root "$(terraform -chdir=terraform/app output -raw backtest_storage_root)"
```

This uses the local SQLite price table once to prepare a shared Parquet snapshot.
Jobs continuing the run read that snapshot and do not need SQLite. The S3 layout
matches the local layout. `--prepare-only --num-strategies 10000` prepares a run's
input and manifest without executing its dummy strategies.
