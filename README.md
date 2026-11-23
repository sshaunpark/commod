# Commod

An example Python repository showing how to structure data scrapers, a Dash
application, and CI/CD workflows in one codebase.

The example app downloads public [EIA natural gas storage data](https://www.eia.gov/dnav/ng/ng_stor_wkly_s1_w.htm),
saves raw responses and SQLite data, and shows storage seasonality and dummy
strategy Sharpe ratios in separate Dash tabs.

## Run with uv

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/getting-started/installation/).
Put your `EIA_API_KEY` in a local `.env` file using `.env.example` as a template.

From the repo root:

```sh
uv sync --frozen
uv run --frozen python -m data.eia.natgas.storage.scrape
uv run --frozen python -m dash_app.app
```

Open http://127.0.0.1:8050. Run the scraper again to refresh the data.
Raw files and the SQLite database live under `storage/`.
[notebooks/database.ipynb](notebooks/database.ipynb) has sample SQL queries.

To read S3 runs in the **Dummy backtests** tab, launch with your AWS profile:

```sh
AWS_PROFILE=commod uv run --frozen python -m dash_app.app
```

The heatmap pairs lookback and drift shrinkage on X, and risk penalty and
turnover penalty on Y. Each cell shows one strategy's Sharpe, without averaging.
Click a cell to inspect its parameters and cumulative returns. Higher values
are green, lower values red; configurations without results or defined Sharpe
are gray. Drag to zoom into the grid. The page refreshes every 30 seconds.
Sharpe uses 252 trading days and a zero risk-free rate.
The S3 location is `BACKTEST_STORAGE_ROOT` in `system/global_config.yaml`.
The environment variable of the same name can point to another S3 root or a
local directory containing backtest runs.

## Run with Docker

Requires Docker Engine and your `EIA_API_KEY` in a local `.env` file.
Run these commands from the repo root.

1. Build the image:

   ```sh
   docker build -t commod:local .
   ```

2. Run the scraper:

   ```sh
   docker run --rm \
     --user "$(id -u):$(id -g)" \
     --env-file .env \
     --mount "type=bind,source=$(pwd)/storage,target=/app/storage" \
     commod:local \
     python -m data.eia.natgas.storage.scrape
   ```

3. Run the dashboard using the same storage and the Linux host's network:

   ```sh
   docker run --rm \
     --user "$(id -u):$(id -g)" \
     --mount "type=bind,source=$(pwd)/storage,target=/app/storage" \
     --network host \
     commod:local \
     gunicorn --config dash_app/gunicorn_config.py dash_app.app:server
   ```

The dashboard is available at http://127.0.0.1:8050. Raw responses, SQLite data,
and caches persist in the mounted `storage/` directory.

## Repository layout

- `dash_app/` — app, components, pages, analysis, charts, caching, refresh jobs, and styling.
- `data/eia/natgas/storage/` — EIA configuration, scraper, and data reader.
- `data/eia/natgas/prices/` — dated EIA futures prices for contracts 1 through 4.
- `strategies/natgas/` — dummy Monte Carlo portfolio selection.
- `backtests/natgas/` — P&L calculation and [dummy run commands](backtests/natgas/README.md).
- `database/` — SQLite schema, reads, and revision-history writes.
- `system/` — global configuration and shared scraper lifecycle.
- `utilities/` — shared hashing helper.
- `storage/` — generated raw snapshots, SQLite database, dashboard caches, and backtest files.
- `notebooks/` — sample SQL queries in `database.ipynb`.
- `tests/` — scraper, database, dashboard, and server startup checks.
- `terraform/` — AWS infrastructure, permissions, and [infrastructure commands](terraform/README.md).
- `kubernetes/dash/` — Dash manifests and [deployment commands](kubernetes/dash/README.md).

## Tests

Tests use pytest with temporary storage and mocked EIA responses. They cover
ingestion, revision history, dashboard behavior, and server startup.

```sh
uv run --frozen pytest
```

## Docker and AWS

The [Dockerfile](Dockerfile) packages the app. The
[GitHub Actions workflow](.github/workflows/build.yaml) tests and builds PRs,
and is configured to publish the Docker image to AWS ECR on pushes to `master`.

Terraform files cover the [initial AWS login setup](terraform/bootstrap/README.md)
and [ECR and GitHub access](terraform/app/README.md).
Dash deployment and rollback use [kubectl](kubernetes/dash/README.md).
