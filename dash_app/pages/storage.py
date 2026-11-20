"""Storage seasonality page and its controls."""

import logging
import sqlite3

import pandas as pd
from dash import Input, Output, State, callback, dcc, html, no_update
from dash.exceptions import PreventUpdate

from dash_app.analysis.storage import DEFAULT_SERIES
from dash_app.caching import storage as storage_cache
from dash_app.charts.storage import empty_figure
from dash_app.components import chart_panel, control_field


logger = logging.getLogger(__name__)
_READ_ERRORS = (sqlite3.Error, OSError, pd.errors.DatabaseError, ValueError, TypeError, RuntimeError)


def _caption(catalog, series):
    latest_week = catalog.get("latest_weeks", {}).get(series)
    if latest_week is None:
        return "No observations available"
    return f"Data through {pd.Timestamp(latest_week):%d %b %Y}"


def layout(initial=None):
    catalog = initial["catalog"] if initial else {}
    options = catalog.get("series_options", [{"label": "Lower 48", "value": DEFAULT_SERIES}])
    selected = catalog.get("default_series", DEFAULT_SERIES)
    years = catalog.get("years", [])
    selected_years = catalog.get("default_years", [])
    figure = initial["figure"] if initial else empty_figure("Storage data is not available yet.")
    return html.Main([
        html.Div([
            html.Div([
                html.H1("Storage seasonality"),
                html.P("Weekly working gas in underground storage", className="page-description"),
            ]),
            html.Span(_caption(catalog, selected), id="storage-caption", className="data-caption"),
        ], className="page-heading"),
        html.Div(id="storage-status", className="status-banner"),
        chart_panel([
            control_field("Series", dcc.Dropdown(
                id="storage-series", options=options, value=selected, clearable=False,
                searchable=False, className="series-dropdown",
            )),
            control_field("Years", dcc.Checklist(
                id="storage-years", options=[{"label": str(year), "value": year} for year in reversed(years)],
                value=selected_years, inline=True, className="year-options",
                labelClassName="year-option", inputClassName="year-input",
            )),
        ], figure),
    ], className="page-content")


@callback(
    Output("storage-series", "options"), Output("storage-series", "value"),
    Output("storage-years", "options"), Output("storage-years", "value"),
    Input("catalog", "data"),
    State("storage-series", "value"), State("storage-years", "value"),
    State("storage-years", "options"),
)
def update_controls(catalog, series, years, previous_options):
    if not catalog:
        raise PreventUpdate
    options = catalog["series_options"]
    available = catalog["years"]
    if series not in {option["value"] for option in options}:
        series = catalog["default_series"]
    previous_years = sorted(option["value"] for option in (previous_options or []))
    # Follow the latest six years only while the user is using that default view.
    if not previous_years or years is None or sorted(years) == previous_years[-6:]:
        selected = catalog["default_years"]
    else:
        selected = [year for year in years if year in available]
    year_options = [{"label": str(year), "value": year} for year in reversed(available)]
    return options, series, year_options, selected


@callback(
    Output("storage-seasonality", "figure"), Output("storage-caption", "children"),
    Output("storage-status", "children"), Output("storage-status", "className"),
    Input("storage-series", "value"), Input("storage-years", "value"), Input("catalog", "data"),
    prevent_initial_call=True,
)
def update_chart(series, years, catalog):
    if not catalog or series not in {option["value"] for option in catalog["series_options"]}:
        raise PreventUpdate
    try:
        return storage_cache.get_figure(series, years), _caption(catalog, series), "", "status-banner"
    except _READ_ERRORS:
        logger.exception("Could not prepare storage seasonality")
        return (no_update, no_update,
                "Could not update storage data. Keeping the current chart; try again shortly.",
                "status-banner status-banner--error")
