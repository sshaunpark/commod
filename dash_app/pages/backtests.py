"""Inspect completed dummy backtests while the rest of a run is still finishing."""

import logging

from botocore.exceptions import BotoCoreError, ClientError
from dash import Input, Output, State, callback, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate
import pandas as pd

from dash_app.caching import backtests as backtest_cache
from dash_app.analysis.backtests import parameter_cell, strategy_for_cell
from dash_app.charts.backtests import strategy_returns_figure, strategy_sharpe_figure
from dash_app.components import chart_panel, control_field


logger = logging.getLogger(__name__)
_READ_ERRORS = (BotoCoreError, ClientError, OSError)


def _summary(view):
    def number(value):
        return f"{value:.2f}" if value is not None else "—"

    entries = [
        ("Completed dummy strategies", f"{view['completed']:,} / {view['expected']:,}",
         f"{view['defined_sharpes']:,} with a defined Sharpe ratio"),
        ("Highest Sharpe in run", number(view["best_sharpe"]), view["best_strategy"] or "Waiting for results"),
        ("Median Sharpe in run", number(view["median_sharpe"]), "Across completed dummy strategies"),
        ("Lowest Sharpe in run", number(view["lowest_sharpe"]), "Across completed dummy strategies"),
    ]
    return [html.Div([
        html.Span(label, className="backtest-stat-label"),
        html.Strong(value, className="backtest-stat-value"),
        html.Small(detail, className="backtest-stat-detail"),
    ], className="backtest-stat") for label, value, detail in entries]


def layout():
    return html.Main([
        dcc.Interval(id="backtest-refresh", interval=30_000, n_intervals=0),
        dcc.Store(id="backtest-view-token"),
        dcc.Store(id="backtest-data"),
        dcc.Store(id="backtest-cell"),
        html.Div([
            html.Div([
                html.H1("Dummy strategy Sharpe ratios"),
                html.P("Compare risk-adjusted returns across dummy natural gas strategies", className="page-description"),
            ]),
            html.Span(id="backtest-progress", className="data-caption"),
        ], className="page-heading"),
        html.Div(id="backtest-runs-status", className="status-banner"),
        html.Div(id="backtest-status", className="status-banner"),
        html.Div(id="backtest-summary", className="backtest-summary"),
        chart_panel([
            control_field("Run", dcc.Dropdown(
                id="backtest-run", options=[], clearable=False, className="series-dropdown",
                placeholder="Loading dummy runs…",
            )),
            html.Div([
                html.Span("Lower Sharpe"), html.Span(className="sharpe-color-ramp"), html.Span("Higher Sharpe"),
                html.Span("No result", className="heatmap-no-result"),
                html.Span("Undefined", className="heatmap-undefined"),
            ], className="sharpe-legend"),
        ], strategy_sharpe_figure(), graph_id="backtest-sharpe", graph_class="four-parameter-chart",
            graph_style={"height": 1160},
            note="Each cell represents one four-parameter configuration and shows that strategy's Sharpe, with no averaging. "
                 "X labels are lookback | drift shrinkage; Y labels are risk penalty | turnover penalty. "
                 "Light gray means no completed result; darker gray means undefined Sharpe. "
                 "Drag to zoom; double-click to reset. Zero risk-free rate; 252 trading days."),
        html.Div(chart_panel([
            html.Div([
                html.H2("Dummy strategy details"),
                html.P("Click a heatmap cell to begin.", id="backtest-cell-caption", className="page-description"),
            ]),
        ], strategy_returns_figure(), graph_id="backtest-selected-returns",
            graph_class="backtest-return-chart", graph_style={"height": 380},
            details=html.Div([
                html.Div(id="backtest-members", className="backtest-members"),
                html.Div(id="backtest-strategy-details", className="backtest-strategy-details"),
                html.Div(id="backtest-detail-status", className="status-banner"),
            ], className="backtest-detail-body"),
            note="The table and curve show the single dummy strategy at the selected four-parameter configuration."),
            className="backtest-detail-panel"),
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
    Output("backtest-data", "data"), Output("backtest-progress", "children"),
    Output("backtest-summary", "children"), Output("backtest-status", "children"),
    Output("backtest-status", "className"), Output("backtest-view-token", "data"),
    Input("backtest-run", "value"), Input("backtest-refresh", "n_intervals"),
    Input("dashboard-page", "value"), State("backtest-view-token", "data"),
)
def load_results(run_id, n_intervals, active_page, previous_token):
    if active_page != "backtests":
        raise PreventUpdate
    if not run_id:
        return None, "", [], "", "status-banner", None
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
    data = {"run_id": run_id, "strategies": view["strategies"]}
    return data, progress, _summary(view), "", "status-banner", view["token"]


@callback(
    Output("backtest-sharpe", "figure"),
    Input("backtest-data", "data"), Input("backtest-cell", "data"),
)
def render_heatmap(data, cell):
    if not data:
        return strategy_sharpe_figure()
    selected = cell if cell and cell["run_id"] == data["run_id"] else None
    return strategy_sharpe_figure(data["strategies"], data["run_id"], selected)


@callback(
    Output("backtest-cell-caption", "children"), Output("backtest-cell", "data"),
    Input("backtest-sharpe", "clickData"), Input("backtest-data", "data"),
    State("backtest-cell", "data"),
)
def choose_strategy(click, data, previous_cell):
    if not data:
        return "Click a heatmap cell to begin.", None
    cell = previous_cell if previous_cell and previous_cell["run_id"] == data["run_id"] else None
    if ctx.triggered_id == "backtest-sharpe" and click:
        point = click["points"][0]
        cell = {"run_id": data["run_id"], **parameter_cell(point["x"], point["y"])}
    if cell is None:
        return "Click a heatmap cell to begin.", None
    caption = (f"Lookback {cell['lookback']} · drift shrinkage {cell['drift_shrinkage']:g} · "
               f"risk penalty {cell['risk_penalty']:g} · turnover penalty {cell['turnover_penalty']:g}")
    return caption, cell


def _members_table(members, selected):
    if not members:
        return html.P("No completed result for this configuration in this run.")
    columns = [
        ("strategy", "Dummy strategy"), ("lookback", "Lookback"), ("risk_penalty", "Risk penalty"),
        ("drift_shrinkage", "Drift shrinkage"), ("turnover_penalty", "Turnover penalty"),
        ("sharpe", "Sharpe"), ("total_return", "Total return"),
    ]

    def value(row, name):
        item = row[name]
        if item is None:
            return "—"
        if name == "sharpe":
            return f"{item:.3f}"
        if name == "total_return":
            return f"{item:+.2%}"
        return str(item)

    return html.Table([
        html.Thead(html.Tr([html.Th(label) for _, label in columns])),
        html.Tbody([html.Tr(
            [html.Td(value(row, name)) for name, _ in columns],
            className="selected-strategy" if row["strategy"] == selected else "",
        ) for row in members]),
    ])


@callback(
    Output("backtest-selected-returns", "figure"), Output("backtest-strategy-details", "children"),
    Output("backtest-members", "children"), Output("backtest-detail-status", "children"),
    Output("backtest-detail-status", "className"),
    Input("backtest-cell", "data"), Input("backtest-data", "data"), Input("dashboard-page", "value"),
)
def render_strategy(cell, data, active_page):
    if active_page != "backtests":
        raise PreventUpdate
    if not data or not cell or cell["run_id"] != data["run_id"]:
        return strategy_returns_figure(), [], [], "", "status-banner"
    record = strategy_for_cell(data["strategies"], cell)
    if record is None:
        return (strategy_returns_figure(message="No completed result for this configuration in this run."),
                [], _members_table([], None), "", "status-banner")
    strategy = record["strategy"]
    table = _members_table([record], strategy)
    try:
        view = backtest_cache.get_strategy_view(data["run_id"], strategy)
    except _READ_ERRORS:
        logger.exception("Could not read selected dummy strategy")
        return (no_update, no_update, no_update, "Could not load this strategy. Keeping the previous details; retry shortly.",
                "status-banner status-banner--error")
    record = view["record"]
    settings = record["parameters"]["dummy_settings"]
    details = [
        html.Strong(strategy),
        html.Span(f"{settings['start_date']} to {settings['end_date']}"),
        html.Span(f"Seed {settings['seed']} · {settings['mc_paths']:,} Monte Carlo paths · "
                  f"{settings['horizon_days']} day horizon"),
    ]
    return view["figure"], details, table, "", "status-banner"
