"""Parameter aggregation and click-through inspection tolerate partial runs."""

from math import sqrt
from types import SimpleNamespace

from botocore.exceptions import NoCredentialsError
from dash import no_update
from dash.exceptions import PreventUpdate
from flask import Flask
from flask_caching import Cache
import pandas as pd
import pytest

from dash_app import app as dashboard
from dash_app.analysis.backtests import PARAMETERS, parameter_axes, parameter_cell, strategy_for_cell, strategy_metrics
from dash_app.charts.backtests import strategy_sharpe_figure
from dash_app.caching import backtests as backtest_cache
from dash_app.pages import backtests as page
from strategies.natgas.dummy_strategies import get_dummy_strategy_config
from tests.test_artifacts import artifacts


RUN_ID = "20261122T022050Z_dummy_test"
DIRECTORY = f"backtests/natgas/runs/{RUN_ID}"
SETTINGS = {
    "initial_date": "2018-12-31", "start_date": "2019-01-01", "end_date": "2023-12-31",
    "seed": 42, "mc_paths": 1000, "horizon_days": 20,
}


@pytest.fixture
def results_store(artifacts, monkeypatch):
    cache = Cache(Flask(__name__), config={"CACHE_TYPE": "SimpleCache"})
    monkeypatch.setattr(backtest_cache, "cache", cache)
    monkeypatch.setattr(backtest_cache, "_store", lambda: artifacts)
    return artifacts


def write_run(store, count=300, run_id=RUN_ID):
    store.write_json(f"backtests/natgas/runs/{run_id}/run.json", {
        "run_id": run_id, "created_at": "2026-11-22T02:20:50+00:00", "dummy": True,
        "strategy_indices": list(range(count)), "dummy_settings": SETTINGS,
    })


def write_strategy(store, index, daily_returns, *, complete=True, parameters=None):
    directory = f"{DIRECTORY}/dummy_{index + 1:05d}"
    data = pd.DataFrame({
        "trade_date": pd.date_range("2019-01-02", periods=len(daily_returns), freq="B"),
        "daily_return": daily_returns,
    })
    store.write(f"{directory}/daily_returns.parquet", data.to_parquet(index=False))
    store.write_json(f"{directory}/parameters.json", {
        "dummy": True, "dummy_strategy": {**get_dummy_strategy_config(index), **(parameters or {})},
        "dummy_settings": SETTINGS,
    })
    if complete:
        store.write_json(f"{directory}/result.json", {"dummy": True, "status": "complete"})


def record(strategy, sharpe, **parameters):
    return {"strategy": strategy, "sharpe": sharpe, "total_return": 0.1, "observations": 100,
            "lookback": 20, "risk_penalty": 0.2, "drift_shrinkage": 0.1,
            "turnover_penalty": 0, **parameters}


def test_zero_completed_results_is_a_normal_waiting_state(results_store):
    write_run(results_store)
    write_strategy(results_store, 0, [0.1], complete=False)
    assert backtest_cache.get_runs()[0]["run_id"] == RUN_ID
    view = backtest_cache.get_run_view(RUN_ID)
    assert view["completed"] == 0 and view["expected"] == 300
    assert view["best_strategy"] is None and view["strategies"] == []
    chart = page.load_results(RUN_ID, 0, "backtests", None)
    assert chart[1] == "0 / 300 completed" and len(chart[2]) == 4
    figure = page.render_heatmap(chart[0], None)
    assert len(figure.data) == 0 and "Waiting" in figure.layout.annotations[0].text


def test_partial_run_ignores_unfinished_results_and_selects_best_sharpe(results_store):
    write_run(results_store)
    write_strategy(results_store, 0, [0.20, -0.10])
    write_strategy(results_store, 1, [0.01, 0.02])
    write_strategy(results_store, 2, [0.9, 0.9], complete=False)
    view = backtest_cache.get_run_view(RUN_ID)
    assert view["completed"] == 2 and view["expected"] == 300
    assert view["best_strategy"] == "dummy_00002"
    assert view["best_sharpe"] == pytest.approx(sqrt(252) * 0.015 / sqrt(0.00005))
    assert len(view["strategies"]) == 2
    assert view["strategies"][1]["total_return"] < view["strategies"][0]["total_return"]


def test_refresh_reuses_immutable_strategy_summaries(results_store, monkeypatch):
    write_run(results_store)
    write_strategy(results_store, 0, [0.1, -0.1])
    reads = []
    original_read = results_store.read_parquet

    def read(path):
        reads.append(path)
        return original_read(path)

    monkeypatch.setattr(results_store, "read_parquet", read)
    first = backtest_cache.get_run_view(RUN_ID)
    assert backtest_cache.get_run_view(RUN_ID)["token"] == first["token"]
    assert len(reads) == 1
    write_strategy(results_store, 1, [0.01, 0.02])
    second = backtest_cache.get_run_view(RUN_ID)
    assert second["completed"] == 2 and second["best_strategy"] == "dummy_00002"
    assert second["token"] != first["token"] and len(reads) == 2
    assert page.load_results(RUN_ID, 2, "backtests", second["token"])[0] is no_update


def test_all_300_strategies_have_individual_cells_in_a_100_by_100_grid(results_store):
    write_run(results_store)
    for index in range(300):
        write_strategy(results_store, index, [(index - 150) / 10000 - 0.01, (index - 150) / 10000 + 0.01])
    view = backtest_cache.get_run_view(RUN_ID)
    figure = strategy_sharpe_figure(view["strategies"], RUN_ID)
    background, heatmap = figure.data
    assert len(heatmap.x) == len(heatmap.y) == 100
    assert sum(value is not None for row in heatmap.z for value in row) == 300
    assert heatmap.zmin == pytest.approx(view["lowest_sharpe"])
    assert heatmap.zmax == pytest.approx(view["best_sharpe"])
    ids = {item[0] for row in heatmap.customdata for item in row if item is not None}
    assert ids == {row["strategy"] for row in view["strategies"]}
    assert heatmap.colorscale[0][1] == "#f08a87" and heatmap.colorscale[-1][1] == "#69c695"
    assert figure.layout.xaxis.title.text == "Lookback | Drift shrinkage"
    assert figure.layout.yaxis.title.text == "Risk penalty | Turnover penalty"
    assert heatmap.colorbar.title.text == "Sharpe"
    assert not any(shape.type == "rect" for shape in figure.layout.shapes)


def test_each_cell_is_one_strategy_without_averaging_and_undefined_differs_from_unrun():
    records = [record("a", 1), record("b", 3, drift_shrinkage=0.2), record("c", None, turnover_penalty=20)]
    figure = strategy_sharpe_figure(records)
    background, heatmap = figure.data
    assert list(heatmap.z[0]) == [1, 3]
    assert list(heatmap.z[1]) == [None, None]
    assert list(background.z[1]) == [1, 0]
    assert heatmap.customdata[0][0][0] == "a" and heatmap.customdata[0][1][0] == "b"
    assert "undefined" in background.customdata[1][0]
    assert "No completed result" in background.customdata[1][1]


def test_axis_pairs_use_numeric_order_and_include_untested_combinations():
    rows = [record("a", 1), record("b", -1, turnover_penalty=20, lookback=40,
                                   drift_shrinkage=0.2, risk_penalty=0.5)]
    x, y = parameter_axes(rows)
    assert x == [(20, 0.1), (20, 0.2), (40, 0.1), (40, 0.2)]
    assert y == [(0.2, 0), (0.2, 20), (0.5, 0), (0.5, 20)]
    figure = strategy_sharpe_figure(rows)
    assert figure.data[1].z[0][0] == 1 and figure.data[1].z[3][3] == -1
    assert sum(value is not None for row in figure.data[1].z for value in row) == 2
    assert list(figure.data[1].x) == ["20 | 0.1", "20 | 0.2", "40 | 0.1", "40 | 0.2"]


def test_saved_parameters_are_authoritative_and_curve_starts_at_zero(results_store):
    write_run(results_store)
    write_strategy(results_store, 0, [0.1, -0.1], parameters={"lookback": 999, "risk_penalty": 3.14})
    view = backtest_cache.get_run_view(RUN_ID)
    assert view["strategies"][0]["lookback"] == 999
    detail = backtest_cache.get_strategy_view(RUN_ID, "dummy_00001")
    assert detail["record"]["risk_penalty"] == 3.14
    curve = detail["figure"].data[0]
    assert curve.y[0] == 0 and curve.y[-1] == pytest.approx(-0.01)
    assert pd.Timestamp(curve.x[0]) == pd.Timestamp("2018-12-31")
    assert curve.name == "dummy_00001"


def test_cell_click_identifies_all_four_parameters_and_preserves_selection_on_refresh(monkeypatch):
    rows = [record("a", 1), record("b", 3, drift_shrinkage=0.2)]
    data = {"run_id": RUN_ID, "strategies": rows}
    click = {"points": [{"x": "20 | 0.2", "y": "0.2 | 0"}]}
    monkeypatch.setattr(page, "ctx", SimpleNamespace(triggered_id="backtest-sharpe"))
    caption, cell = page.choose_strategy(click, data, None)
    assert strategy_for_cell(rows, cell)["strategy"] == "b"
    assert "drift shrinkage 0.2" in caption and "turnover penalty 0" in caption
    assert parameter_cell("20 | 0.2", "0.2 | 0") == {name: cell[name] for name in PARAMETERS}
    monkeypatch.setattr(page, "ctx", SimpleNamespace(triggered_id="backtest-data"))
    assert page.choose_strategy(click, data, cell)[1] == cell
    assert sum(shape.type == "rect" for shape in page.render_heatmap(data, cell).layout.shapes) == 1
    assert page.choose_strategy(click, {**data, "run_id": "another-run"}, cell)[1] is None


def test_cell_selection_distinguishes_drift_and_turnover():
    rows = [record("a", 1), record("b", 3, drift_shrinkage=0.2), record("c", 2, turnover_penalty=20)]
    assert strategy_for_cell(rows, parameter_cell("20 | 0.2", "0.2 | 0"))["strategy"] == "b"
    assert strategy_for_cell(rows, parameter_cell("20 | 0.1", "0.2 | 20"))["strategy"] == "c"
    assert strategy_for_cell(rows, parameter_cell("20 | 0.2", "0.2 | 20")) is None


def test_selected_strategy_details_include_table_and_single_curve(results_store):
    write_run(results_store)
    write_strategy(results_store, 0, [0.1, -0.1])
    rows = backtest_cache.get_run_view(RUN_ID)["strategies"]
    cell = {"run_id": RUN_ID, **{name: rows[0][name] for name in PARAMETERS}}
    outputs = page.render_strategy(cell, {"run_id": RUN_ID, "strategies": rows}, "backtests")
    assert len(outputs[0].data) == 1 and outputs[0].data[0].name == "dummy_00001"
    assert outputs[1][0].children == "dummy_00001"
    assert outputs[2].children[1].children[0].className == "selected-strategy"
    assert outputs[3] == ""


def test_unknown_or_empty_cell_does_not_read_a_strategy(monkeypatch):
    monkeypatch.setattr(backtest_cache, "get_strategy_view", lambda *args: pytest.fail("No strategy should be read"))
    cell = {"run_id": RUN_ID, **parameter_cell("20 | 0.1", "0.2 | 0")}
    outputs = page.render_strategy(cell, {"run_id": RUN_ID, "strategies": []}, "backtests")
    assert len(outputs[0].data) == 0


def test_run_selection_preserves_the_users_selected_run(results_store):
    write_run(results_store, run_id="older-run")
    write_run(results_store, run_id="newer-run")
    assert page.update_runs(0, "backtests", "older-run")[1] == "older-run"
    assert len(page.update_runs(0, "backtests", None)[0]) == 2


def test_sharpe_uses_arithmetic_daily_returns_sample_std_and_zero_risk_free_rate():
    stats = strategy_metrics(pd.DataFrame({"daily_return": [0.1, -0.1]}))
    assert stats["sharpe"] == 0
    assert stats["total_return"] == pytest.approx(-0.01)
    assert stats["observations"] == 2
    stats = strategy_metrics(pd.DataFrame({"daily_return": [0.01, 0.02, 0.03]}))
    assert stats["sharpe"] == pytest.approx(sqrt(252) * 2)


@pytest.mark.parametrize("returns", [[], [0.01], [0, 0], [0.1] * 7, [float("nan"), float("nan")]])
def test_undefined_sharpe_never_becomes_zero_or_infinity(returns):
    assert strategy_metrics(pd.DataFrame({"daily_return": returns}))["sharpe"] is None


def test_storage_tab_does_not_request_backtest_results(monkeypatch):
    monkeypatch.setattr(backtest_cache, "get_runs", lambda: pytest.fail("Storage must not request S3 results"))
    with pytest.raises(PreventUpdate):
        page.update_runs(0, "storage", None)
    with pytest.raises(PreventUpdate):
        page.load_results(RUN_ID, 0, "storage", None)
    with pytest.raises(PreventUpdate):
        page.render_strategy(None, None, "storage")
    assert dashboard.select_page("backtests") == ({"display": "none"}, {})


def test_aws_login_failure_preserves_the_existing_view_and_selected_curve(monkeypatch):
    def fail(*args):
        raise NoCredentialsError()

    monkeypatch.setattr(backtest_cache, "get_run_view", fail)
    outputs = page.load_results(RUN_ID, 1, "backtests", "previous-view")
    assert all(value is no_update for value in outputs[:3])
    assert "Keeping the current chart" in outputs[3]
    monkeypatch.setattr(backtest_cache, "get_strategy_view", fail)
    data = {"run_id": RUN_ID, "strategies": [record("a", 1)]}
    cell = {"run_id": RUN_ID, **parameter_cell("20 | 0.1", "0.2 | 0")}
    outputs = page.render_strategy(cell, data, "backtests")
    assert all(value is no_update for value in outputs[:3])
    assert "previous details" in outputs[3]
