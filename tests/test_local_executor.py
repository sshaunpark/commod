"""Exercise real worker processes against isolated local artifacts."""

import os

import pandas as pd

from backtests.natgas import run_dummy as runner
from system.artifacts import ArtifactStore
from tests.test_dummy_runs import dummy_run_prices, FAST_SETTINGS


def test_process_pool_jobs_match_direct_execution_and_use_separate_processes(tmp_path, dummy_run_prices):
    store = ArtifactStore(tmp_path)
    manifest = runner.prepare_dummy_run(store, dummy_run_prices, strategy_indices=range(4), settings=FAST_SETTINGS)
    previous = os.environ.get("OPENBLAS_NUM_THREADS")
    results = runner.run_local_strategies(store.root, manifest["run_id"], range(4))
    assert runner.LOCAL_WORKERS == 4
    assert len(results) == 4
    assert 1 <= len({item["worker_pid"] for item in results}) <= 4
    assert all(item["worker_pid"] != os.getpid() for item in results)
    assert os.environ.get("OPENBLAS_NUM_THREADS") == previous
    for index in range(4):
        expected = runner.dummy.generate_dummy_portfolio(index, dummy_run_prices, **manifest["dummy_settings"])
        prefix = f"backtests/natgas/runs/{manifest['run_id']}/dummy_{index + 1:05d}"
        pd.testing.assert_frame_equal(store.read_parquet(f"{prefix}/dummy_portfolios.parquet"), expected)
        pd.testing.assert_frame_equal(store.read_parquet(f"{prefix}/daily_returns.parquet"),
                                      runner.calculate_returns(expected, dummy_run_prices))
