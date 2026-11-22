"""Run the actual dummy pipeline with small workloads and both storage backends."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from backtests.natgas import run_dummy as runner
from data.eia.natgas.prices.contracts import dated_contract, settlement_dates
from tests.test_artifacts import artifacts


@pytest.fixture
def dummy_run_prices():
    rows = [(day, dated_contract(day.date(), rank), 3 + rank / 10 + .02 * np.sin(index / 3 + rank))
            for index, day in enumerate(settlement_dates(date(2018, 1, 2), date(2019, 1, 10)))
            for rank in (1, 2, 3, 4)]
    return pd.DataFrame(rows, columns=["trade_date", "contract", "value"])


FAST_SETTINGS = {"mc_paths": 8, "candidate_count": 8, "horizon_days": 2, "end_date": "2019-01-10"}


def test_complete_dummy_run_preserves_inputs_parameters_and_real_returns(artifacts, dummy_run_prices):
    manifest = runner.prepare_dummy_run(
        artifacts, dummy_run_prices, strategy_indices=[0], settings=FAST_SETTINGS,
    )
    result = runner.run_dummy_strategy(artifacts, manifest["run_id"], 0)
    prefix = f"backtests/natgas/runs/{manifest['run_id']}/dummy_00001"
    parameters = artifacts.read_json(f"{prefix}/parameters.json")
    portfolio = artifacts.read_parquet(f"{prefix}/dummy_portfolios.parquet")
    returns = artifacts.read_parquet(f"{prefix}/daily_returns.parquet")
    assert returns.columns.tolist() == ["trade_date", "pnl", "daily_return", "nav"]
    assert result["status"] == "complete" and result["dummy"] is True
    assert result["portfolio_rows"] == 24 and result["return_rows"] == 7
    assert parameters["dummy_settings"]["seed"] == 42
    assert parameters["dummy_settings"]["mc_paths"] == 8
    assert parameters["dummy_strategy"]["lookback"] == 20
    assert parameters["dummy_position_settings"]["lot_step"] == 10
    assert parameters["backtest_settings"]["initial_capital"] == 100_000_000
    assert manifest["dummy_settings"]["initial_date"] == "2018-12-31"
    expected_portfolio = runner.dummy.generate_dummy_portfolio(0, dummy_run_prices, **manifest["dummy_settings"])
    pd.testing.assert_frame_equal(portfolio, expected_portfolio)
    pd.testing.assert_frame_equal(returns, runner.calculate_returns(expected_portfolio, dummy_run_prices))
    assert not artifacts.exists(f"backtests/natgas/runs/{manifest['run_id']}/code.zip")
    assert set(manifest["source"]) == {"git_commit", "git_dirty"}
    assert manifest["container_image"] is None
    assert parameters["container_image"] is None
    assert result["execution_mode"] == "local_python"


def test_price_snapshots_are_reusable_and_existing_jobs_do_not_recompute(artifacts, dummy_run_prices, monkeypatch):
    first = runner.prepare_dummy_run(artifacts, dummy_run_prices, strategy_indices=[0], settings=FAST_SETTINGS)
    runner.run_dummy_strategy(artifacts, first["run_id"], 0)
    monkeypatch.setattr(runner, "get_prices", lambda: pytest.fail("Pinned snapshots must not need SQLite"))
    second = runner.prepare_dummy_run(
        artifacts, snapshot_id=first["price_snapshot"]["sha256"], strategy_indices=[0], settings=FAST_SETTINGS,
    )
    assert first["run_id"] != second["run_id"]
    assert first["price_snapshot"] == second["price_snapshot"]
    monkeypatch.setattr(runner.dummy, "generate_dummy_portfolio", lambda *args, **kwargs: pytest.fail("Already complete"))
    assert runner.run_dummy_strategy(artifacts, first["run_id"], 0)["status"] == "complete"


def test_modified_input_cannot_produce_a_mislabeled_result(artifacts, dummy_run_prices):
    manifest = runner.prepare_dummy_run(artifacts, dummy_run_prices, strategy_indices=[0], settings=FAST_SETTINGS)
    path = manifest["price_snapshot"]["path"]
    if artifacts.client:
        artifacts.client.objects[artifacts.bucket, artifacts._key(path)] = b"changed"
    else:
        from pathlib import Path
        (Path(artifacts.root) / path).write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum mismatch"):
        runner.run_dummy_strategy(artifacts, manifest["run_id"], 0)
    assert not artifacts.exists(f"backtests/natgas/runs/{manifest['run_id']}/dummy_00001/result.json")


def test_repeat_run_uses_saved_settings_and_produces_identical_portfolios_and_returns(artifacts, dummy_run_prices):
    original = runner.prepare_dummy_run(
        artifacts, dummy_run_prices, strategy_indices=[0], settings={**FAST_SETTINGS, "seed": 731},
        initial_capital=75_000_000,
    )
    first = runner.run_dummy_strategy(artifacts, original["run_id"], 0)
    repeated_id = runner.main(["--storage-root", artifacts.root, "--repeat-run", original["run_id"]])
    assert repeated_id != original["run_id"]
    repeated = artifacts.read_json(f"backtests/natgas/runs/{repeated_id}/dummy_00001/result.json")
    for name in ("dummy_portfolios.parquet", "daily_returns.parquet"):
        assert first["files"][name] == repeated["files"][name]


def test_jobs_record_actual_image_and_reject_a_different_image(artifacts, dummy_run_prices, monkeypatch):
    image = "471112859197.dkr.ecr.us-east-1.amazonaws.com/commod@sha256:" + "a" * 64
    manifest = runner.prepare_dummy_run(
        artifacts, dummy_run_prices, strategy_indices=[0], settings=FAST_SETTINGS, container_image=image,
    )
    with pytest.raises(ValueError, match="container image recorded"):
        runner.run_dummy_strategy(artifacts, manifest["run_id"], 0)
    execution = {"execution_mode": "container", "container_image": image,
                 "source": {"git_commit": "built-commit", "git_dirty": None}}
    monkeypatch.setattr(runner, "execution_info", lambda root: execution)
    result = runner.run_dummy_strategy(artifacts, manifest["run_id"], 0)
    parameters = artifacts.read_json(f"backtests/natgas/runs/{manifest['run_id']}/dummy_00001/parameters.json")
    assert result["container_image"] == image
    assert parameters["container_image"] == image
    assert parameters["source"]["git_commit"] == "built-commit"
    assert result["execution_mode"] == "container"


def test_job_cannot_silently_use_different_position_rules(artifacts, dummy_run_prices, monkeypatch):
    manifest = runner.prepare_dummy_run(artifacts, dummy_run_prices, strategy_indices=[0], settings=FAST_SETTINGS)
    monkeypatch.setattr(runner.dummy, "DUMMY_LOT_STEP", 100)
    with pytest.raises(ValueError, match="position settings do not match"):
        runner.run_dummy_strategy(artifacts, manifest["run_id"], 0)
