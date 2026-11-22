"""Read dummy run results from S3 or disk, caching immutable completed files."""

from concurrent.futures import ThreadPoolExecutor
import os

from dash_app.analysis.backtests import cumulative_returns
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


def get_run_view(run_id):
    store = _store()
    directory = f"{RUNS_DIRECTORY}/{run_id}"
    manifest = _read(store, f"{directory}/run.json")
    files = set(store.list_files(directory))
    # result.json is written last, after the complete return history is saved.
    completed = [f"dummy_{index + 1:05d}" for index in manifest["strategy_indices"]
                 if f"{directory}/dummy_{index + 1:05d}/result.json" in files]
    token = "dummy-backtests:v1:view:" + compute_hash(store.location(directory) + str(completed))
    view = cache.get(token)
    if view is not None:
        return view

    def read_returns(strategy):
        return _read(store, f"{directory}/{strategy}/daily_returns.parquet")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = dict(zip(completed, pool.map(read_returns, completed)))
    history = cumulative_returns(results, manifest["dummy_settings"]["initial_date"])
    best = history.iloc[-1].idxmax() if not history.empty else None
    view = {
        "token": token,
        "figure": strategy_returns_figure(history, run_id),
        "completed": len(completed),
        "expected": len(manifest["strategy_indices"]),
        "best_strategy": best,
        "best_return": float(history[best].iloc[-1]) if best else None,
    }
    cache.set(token, view, timeout=60)
    return view
