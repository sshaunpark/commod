"""Inspect completed dummy backtests while the rest of a run is still finishing."""

import logging

from botocore.exceptions import BotoCoreError, ClientError
from dash import Input, Output, State, callback, dcc, html, no_update
from dash.exceptions import PreventUpdate
import pandas as pd

from dash_app.caching import backtests as backtest_cache
from dash_app.charts.backtests import strategy_returns_figure
from dash_app.components import chart_panel, control_field


logger = logging.getLogger(__name__)
_READ_ERRORS = (BotoCoreError, ClientError, OSError)


def layout():
    return html.Main([
        dcc.Interval(id="backtest-refresh", interval=30_000, n_intervals=0),
        dcc.Store(id="backtest-view-token"),
        html.Div([
            html.Div([
                html.H1("Dummy strategy backtests"),
                html.P("Cumulative returns from dummy natural gas strategies", className="page-description"),
            ]),
            html.Span(id="backtest-progress", className="data-caption"),
        ], className="page-heading"),
        html.Div(id="backtest-runs-status", className="status-banner"),
        html.Div(id="backtest-status", className="status-banner"),
        chart_panel([
            control_field("Run", dcc.Dropdown(
                id="backtest-run", options=[], clearable=False, className="series-dropdown",
                placeholder="Loading dummy runs…",
            )),
            html.Div(id="backtest-best", className="backtest-best"),
        ], strategy_returns_figure(), graph_id="backtest-returns",
            note="Thin gray lines show completed dummy strategies. Blue marks the highest total return "
                 "among completed strategies. Refreshes every 30 seconds."),
    ], className="page-content backtest-page")


@callback(
    Output("backtest-run", "options"), Output("backtest-run", "value"),
    Output("backtest-runs-status", "children"), Output("backtest-runs-status", "className"),
    Input("backtest-refresh", "n_intervals"), Input("dashboard-page", "value"),
    State("backtest-run", "value"),
)
def update_runs(n_intervals, active_page, selected):
    if active_page != "backtests":
        raise PreventUpdate
    try:
        runs = backtest_cache.get_runs()
    except _READ_ERRORS:
        logger.exception("Could not list dummy backtest runs")
        return no_update, no_update, "Could not load dummy runs. Check the AWS login and retry.", "status-banner status-banner--error"
    options = [{
        "label": f"{pd.Timestamp(run['created_at']):%Y-%m-%d %H:%M UTC} · "
                 f"{len(run['strategy_indices'])} dummy strategies",
        "value": run["run_id"],
    } for run in runs]
    selected = selected if selected in {option["value"] for option in options} else next(iter(options), {}).get("value")
    return options, selected, "" if runs else "No dummy runs are available yet.", "status-banner"


@callback(
    Output("backtest-returns", "figure"), Output("backtest-progress", "children"),
    Output("backtest-best", "children"), Output("backtest-status", "children"),
    Output("backtest-status", "className"), Output("backtest-view-token", "data"),
    Input("backtest-run", "value"), Input("backtest-refresh", "n_intervals"),
    Input("dashboard-page", "value"), State("backtest-view-token", "data"),
)
def update_chart(run_id, n_intervals, active_page, previous_token):
    if active_page != "backtests":
        raise PreventUpdate
    if not run_id:
        return strategy_returns_figure(message="Select a dummy run to display."), "", "", "", "status-banner", None
    try:
        view = backtest_cache.get_run_view(run_id)
    except _READ_ERRORS:
        logger.exception("Could not read dummy backtest results")
        return (no_update, no_update, no_update,
                "Could not refresh results. Keeping the current chart and retrying automatically.",
                "status-banner status-banner--error", no_update)
    if view["token"] == previous_token:
        return no_update, no_update, no_update, "", "status-banner", no_update
    progress = f"{view['completed']:,} / {view['expected']:,} completed"
    best = (f"Best completed: {view['best_strategy']} · {view['best_return']:+.2%}"
            if view["best_strategy"] else "Waiting for the first completed strategy.")
    return view["figure"], progress, best, "", "status-banner", view["token"]
