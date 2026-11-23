"""Read dummy run results from S3 or disk, caching immutable completed files."""

from concurrent.futures import ThreadPoolExecutor
import os

import pandas as pd

from dash_app.analysis.backtests import PARAMETERS, strategy_metrics
from dash_app.caching.backend import cache
from dash_app.charts.backtests import strategy_returns_figure
from system.artifacts import ArtifactStore
from system.config_reader import read_config
from utilities.hash import compute_hash


RUNS_DIRECTORY = "backtests/natgas/runs"


def _store():
    return ArtifactStore(os.environ.get("BACKTEST_STORAGE_ROOT") or read_config()["BACKTEST_STORAGE_ROOT"])


def _read(store, path):
    key = "dummy-backtests:v1:file:" + compute_hash(store.location(path))
    value = cache.get(key)
    if value is None:
        value = store.read_json(path) if path.endswith(".json") else store.read_parquet(path)
        cache.set(key, value, timeout=0)
    return value


def get_runs():
    """Discover run manifests, including runs with no completed strategies yet."""
    store = _store()
    paths = [path for path in store.list_files(RUNS_DIRECTORY) if path.endswith("/run.json")]
    return [_read(store, path) for path in sorted(paths, reverse=True)]


def _strategy_record(store, directory, strategy):
    """Use the parameters saved by the executing image, not today's strategy code."""
    path = f"{directory}/{strategy}"
    key = "dummy-parameters:v1:strategy:" + compute_hash(store.location(path))
    record = cache.get(key)
    if record is None:
        parameters = store.read_json(f"{path}/parameters.json")
        record = {
            "strategy": strategy,
            **{name: parameters["dummy_strategy"][name] for name in PARAMETERS},
            **strategy_metrics(store.read_parquet(f"{path}/daily_returns.parquet")),
            "parameters": parameters,
        }
        cache.set(key, record, timeout=0)
    return record


def get_run_view(run_id):
    store = _store()
    directory = f"{RUNS_DIRECTORY}/{run_id}"
    manifest = _read(store, f"{directory}/run.json")
    files = set(store.list_files(directory))
    # result.json is written last, after the complete return history is saved.
    strategies = [f"dummy_{index + 1:05d}" for index in sorted(manifest["strategy_indices"])]
    completed = [strategy for strategy in strategies if f"{directory}/{strategy}/result.json" in files]
    token = "dummy-parameters:v1:view:" + compute_hash(store.location(directory) + str(completed))
    view = cache.get(token)
    if view is not None:
        return view

    def read_metrics(strategy):
        record = _strategy_record(store, directory, strategy)
        return {name: value for name, value in record.items() if name != "parameters"}

    with ThreadPoolExecutor(max_workers=8) as pool:
        metrics = dict(zip(completed, pool.map(read_metrics, completed)))
    sharpes = pd.Series({strategy: stats["sharpe"] for strategy, stats in metrics.items()}, dtype="float64").dropna()
    best = sharpes.idxmax() if not sharpes.empty else None
    view = {
        "token": token,
        "strategies": list(metrics.values()),
        "run_id": run_id,
        "completed": len(completed),
        "expected": len(manifest["strategy_indices"]),
        "best_strategy": best,
        "best_sharpe": float(sharpes[best]) if best else None,
        "median_sharpe": float(sharpes.median()) if not sharpes.empty else None,
        "lowest_sharpe": float(sharpes.min()) if not sharpes.empty else None,
        "defined_sharpes": len(sharpes),
    }
    cache.set(token, view, timeout=60)
    return view


def get_strategy_view(run_id, strategy):
    """Fetch the selected return history only when a strategy is inspected."""
    store = _store()
    directory = f"{RUNS_DIRECTORY}/{run_id}"
    record = _strategy_record(store, directory, strategy)
    returns = _read(store, f"{directory}/{strategy}/daily_returns.parquet")
    initial_date = record["parameters"]["dummy_settings"]["initial_date"]
    return {
        "record": record,
        "figure": strategy_returns_figure(returns, strategy, initial_date),
    }
