"""Dummy result charts tolerate partial runs and discover new completed outputs."""

from botocore.exceptions import NoCredentialsError
from dash import no_update
from dash.exceptions import PreventUpdate
from flask import Flask
from flask_caching import Cache
import pandas as pd
import pytest

from dash_app import app as dashboard
from dash_app.analysis.backtests import cumulative_returns
from dash_app.caching import backtests as backtest_cache
from dash_app.pages import backtests as page
from tests.test_artifacts import artifacts


RUN_ID = "20261122T022050Z_dummy_test"
DIRECTORY = f"backtests/natgas/runs/{RUN_ID}"


@pytest.fixture
def results_store(artifacts, monkeypatch):
    cache = Cache(Flask(__name__), config={"CACHE_TYPE": "SimpleCache"})
    monkeypatch.setattr(backtest_cache, "cache", cache)
    monkeypatch.setattr(backtest_cache, "_store", lambda: artifacts)
    return artifacts


def write_run(store, count=300, run_id=RUN_ID):
    store.write_json(f"backtests/natgas/runs/{run_id}/run.json", {
        "run_id": run_id, "created_at": "2026-11-22T02:20:50+00:00", "dummy": True,
        "strategy_indices": list(range(count)), "dummy_settings": {"initial_date": "2018-12-31"},
    })


def write_strategy(store, index, daily_returns, *, complete=True):
    directory = f"{DIRECTORY}/dummy_{index + 1:05d}"
    data = pd.DataFrame({
        "trade_date": pd.date_range("2019-01-02", periods=len(daily_returns), freq="B"),
        "daily_return": daily_returns,
    })
    store.write(f"{directory}/daily_returns.parquet", data.to_parquet(index=False))
    if complete:
        store.write_json(f"{directory}/result.json", {"dummy": True, "status": "complete"})


def test_zero_completed_results_is_a_normal_waiting_state(results_store):
    write_run(results_store)
    write_strategy(results_store, 0, [0.1], complete=False)
    assert backtest_cache.get_runs()[0]["run_id"] == RUN_ID
    view = backtest_cache.get_run_view(RUN_ID)
    assert view["completed"] == 0 and view["expected"] == 300
    assert view["best_strategy"] is None and len(view["figure"].data) == 0
    assert "Waiting" in view["figure"].layout.annotations[0].text
    chart = page.update_chart(RUN_ID, 0, "backtests", None)
    assert chart[1] == "0 / 300 completed" and "Waiting" in chart[2]


def test_partial_run_ignores_unfinished_files_and_selects_best_final_return(results_store):
    write_run(results_store)
    write_strategy(results_store, 0, [0.1, -0.1])
    write_strategy(results_store, 1, [0.02, 0.02])
    write_strategy(results_store, 2, [0.9, 0.9], complete=False)
    view = backtest_cache.get_run_view(RUN_ID)
    assert view["completed"] == 2 and view["expected"] == 300
    assert view["best_strategy"] == "dummy_00002"
    assert view["best_return"] == pytest.approx(0.0404)
    gray, blue = view["figure"].data
    assert gray.line.color == "#9ca3af" and blue.line.color == "#2563eb"
    assert gray.line.width < blue.line.width and blue.y[0] == 0
    assert gray.y[-1] == pytest.approx(-0.01)


def test_refresh_adds_completed_strategies_and_reuses_cached_histories(results_store, monkeypatch):
    write_run(results_store)
    write_strategy(results_store, 0, [0.1])
    reads = []
    original_read = results_store.read_parquet

    def read(path):
        reads.append(path)
        return original_read(path)

    monkeypatch.setattr(results_store, "read_parquet", read)
    first = backtest_cache.get_run_view(RUN_ID)
    assert backtest_cache.get_run_view(RUN_ID)["token"] == first["token"]
    assert len(reads) == 1
    write_strategy(results_store, 1, [0.2])
    second = backtest_cache.get_run_view(RUN_ID)
    assert second["completed"] == 2 and second["best_strategy"] == "dummy_00002"
    assert second["token"] != first["token"] and len(reads) == 2
    unchanged = page.update_chart(RUN_ID, 2, "backtests", second["token"])
    assert unchanged[0] is no_update


def test_all_300_strategies_are_drawn_with_one_blue_winner(results_store):
    write_run(results_store)
    for index in range(300):
        write_strategy(results_store, index, [(index + 1) / 10_000])
    view = backtest_cache.get_run_view(RUN_ID)
    assert view["completed"] == view["expected"] == 300
    assert len(view["figure"].data) == 300
    assert sum(trace.line.color == "#9ca3af" for trace in view["figure"].data) == 299
    assert view["figure"].data[-1].name == "dummy_00300 · best completed"


def test_run_selection_keeps_the_users_selected_run(results_store):
    write_run(results_store, run_id="older-run")
    write_run(results_store, run_id="newer-run")
    assert page.update_runs(0, "backtests", "older-run")[1] == "older-run"
    assert len(page.update_runs(0, "backtests", None)[0]) == 2


def test_cumulative_returns_are_compounded_and_begin_at_zero():
    data = pd.DataFrame({"trade_date": pd.to_datetime(["2019-01-02", "2019-01-03"]),
                         "daily_return": [0.1, -0.1]})
    curve = cumulative_returns({"dummy_test": data}, "2018-12-31")
    assert curve.iloc[0, 0] == 0
    assert curve.iloc[-1, 0] == pytest.approx(-0.01)


def test_storage_tab_does_not_request_backtest_results(monkeypatch):
    monkeypatch.setattr(backtest_cache, "get_runs", lambda: pytest.fail("Storage must not request S3 results"))
    with pytest.raises(PreventUpdate):
        page.update_runs(0, "storage", None)
    with pytest.raises(PreventUpdate):
        page.update_chart(RUN_ID, 0, "storage", None)
    assert dashboard.select_page("backtests") == ({"display": "none"}, {})


def test_aws_login_failure_preserves_the_existing_chart(monkeypatch):
    def fail(run_id):
        raise NoCredentialsError()

    monkeypatch.setattr(backtest_cache, "get_run_view", fail)
    chart = page.update_chart(RUN_ID, 1, "backtests", "previous-view")
    assert all(value is no_update for value in chart[:3])
    assert "Keeping the current chart" in chart[3]
