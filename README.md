# Commod

An example Python repository showing how to structure data scrapers, a Dash
application, and CI/CD workflows in one codebase.

The example app downloads public [EIA natural gas storage data](https://www.eia.gov/dnav/ng/ng_stor_wkly_s1_w.htm),
saves raw responses and SQLite data, and shows one seasonality chart in Dash.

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

## Run with Docker

Requires Docker Engine and your `EIA_API_KEY` in a local `.env` file.
Prefix the Docker commands with `sudo` if your Linux setup requires it.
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

Open http://127.0.0.1:8050. Run one dashboard at a time on port 8050.
Press Ctrl+C to stop it. Raw files, SQLite data, and caches remain in your local
`storage/` directory after the containers are removed.
Startup prints the local and network URLs, as it does when running with uv.
Host networking makes the dashboard available on the Linux host's network interfaces.
To use a different port, add `--env PORT=9050` before `commod:local`.

## Repository layout

- `dash_app/` — app, components, pages, analysis, charts, caching, refresh jobs, and styling.
- `data/eia/natgas/storage/` — EIA configuration, scraper, and data reader.
- `database/` — SQLite schema, reads, and revision-history writes.
- `system/` — global configuration and shared scraper lifecycle.
- `utilities/` — shared hashing helper.
- `storage/` — generated raw snapshots, SQLite database, and dashboard caches.
- `notebooks/` — sample SQL queries in `database.ipynb`.
- `tests/` — scraper, database, dashboard, and server startup checks.
- `terraform/` — AWS login setup, ECR repository, and GitHub Actions permissions.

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
and [ECR and GitHub access](terraform/app/README.md). Kubernetes deployment is
planned.
