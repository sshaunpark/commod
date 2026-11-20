# Commod

Download EIA's weekly working natural gas storage history, archive the raw API
responses, and retain revisions in a local SQLite database. The first dataset
contains eight weekly series from January 1, 2010: Lower 48, East, Midwest,
Mountain, Pacific, South Central, South Central Salt, and South Central Nonsalt.

## Setup and run

Run these commands from the `commod` repository directory. Install
[uv](https://docs.astral.sh/uv/getting-started/installation/) first if needed.

1. Install the locked Python dependencies:

   ```sh
   uv sync --frozen
   ```

2. Download the complete history and populate SQLite:

   ```sh
   uv run --frozen python -m data.eia.natgas.storage.scrape
   ```

3. Run that same scraper command whenever you want to refresh the data.
   An identical raw download skips processing. New or revised observations
   are stored transactionally, preserving their earlier values.

Set `EIA_API_KEY` in a local `.env` file (see `.env.example`); Git ignores that
file. Deployments can supply the environment variable through AWS Secrets Manager.

## Run the dashboard

```sh
uv run --frozen python -m dash_app.app
```

The server listens on `0.0.0.0:8050`. Open http://127.0.0.1:8050 locally or
`http://<server-ip>:8050` from another computer. Select a storage series and
the years to compare. Data comes from the local SQLite database.
Caches warm at startup and refresh every 20 minutes. Open pages check for
database changes every minute. Debug mode and automatic code reloading are enabled.

## Data and history

Source: [EIA weekly natural gas storage](https://www.eia.gov/dnav/ng/ng_stor_wkly_s1_w.htm).
Values are weekly inventory levels in billion cubic feet (`BCF`).

Raw responses go to `storage/raw/`; observations and revisions go to
`storage/db/main.db`. The data API supports current and `as_of` reads based on
local capture time.

Lower 48 includes the five regions; Salt and Nonsalt subdivide South Central.

## Repository layout

- `dash_app/` — app, shared components, pages, analysis, charts, caching, refresh jobs, and styling.
- `data/eia/natgas/storage/` — EIA configuration, scraper, and data reader.
- `database/` — SQLite schema, reads, and temporal writes.
- `system/` — global paths and shared scraper lifecycle.
- `utilities/` — shared hashing helper.
- `storage/` — generated raw snapshots, SQLite data, and reserved cache directory.
- `notebooks/` — examples for exploring the data, starting with `database.ipynb`.
- `tests/` — mocked ingestion and revision-history checks.

Open `notebooks/database.ipynb` in VS Code and select the project's `.venv`
Python environment as its kernel to run the sample SQL queries.

## Tests

Tests use temporary storage and mocked EIA responses:

```sh
uv run --frozen pytest
```
