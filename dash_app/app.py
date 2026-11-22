"""Run with: uv run --frozen python -m dash_app.app."""

import logging
import os
import socket
import sqlite3

import pandas as pd
from dash import Dash, Input, Output, State, callback, dcc, html, no_update
from dash.exceptions import PreventUpdate

from database.database import get_change_token
from dash_app.caching import backend as cache_backend, storage as storage_cache
from dash_app.jobs import start_cache_jobs
from dash_app.pages import backtests, storage


def _hide_bind_url(record):
    return not (isinstance(record.msg, str) and record.msg.startswith("Dash is running on "))


def _network_ip():
    try:
        # Select the outgoing interface without sending a network packet.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 80))
            address = probe.getsockname()[0]
    except OSError:
        return None
    return address if not address.startswith("127.") else None


def print_startup_urls(port, *, show_network_address=True):
    """Print browser addresses after the dashboard is ready to serve."""
    if browser_url := os.environ.get("DASHBOARD_URL"):
        print(f"Open dashboard: {browser_url}", flush=True)
    else:
        print(f"Open locally: http://127.0.0.1:{port}/", flush=True)
    if show_network_address and (address := _network_ip()):
        print(f"Network address: http://{address}:{port}/", flush=True)


app = Dash(__name__, title="Commod · Natural gas", update_title=None)
server = app.server
cache_backend.init_cache(server)


def create_layout(initial=None):
    return html.Div([
        dcc.Store(id="catalog", data=initial["catalog"] if initial else None),
        dcc.Interval(id="auto-refresh", interval=60_000, n_intervals=0),
        html.Header([
            html.Span("commod", className="brand"),
            html.Span("Natural gas", className="brand-description"),
        ], className="app-header"),
        dcc.Tabs(id="dashboard-page", value="storage", className="page-tabs", children=[
            dcc.Tab(label="Storage", value="storage", className="page-tab", selected_className="page-tab--selected"),
            dcc.Tab(label="Dummy backtests", value="backtests", className="page-tab", selected_className="page-tab--selected"),
        ]),
        html.Div([
            html.Div(id="app-status", className="status-banner"),
            storage.layout(initial),
        ], id="storage-page"),
        html.Div(backtests.layout(), id="backtests-page", style={"display": "none"}),
        html.Footer([
            "Source: ",
            html.A("U.S. Energy Information Administration",
                   href="https://www.eia.gov/dnav/ng/ng_stor_wkly_s1_w.htm", target="_blank", rel="noreferrer"),
        ], className="app-footer"),
    ], className="app-shell")


def serve_layout():
    try:
        initial = storage_cache.initial_storage()
    except OSError:
        initial = None
    return create_layout(initial)


app.layout = serve_layout


@callback(
    Output("storage-page", "style"), Output("backtests-page", "style"),
    Input("dashboard-page", "value"),
)
def select_page(page):
    return ({"display": "none"}, {}) if page == "backtests" else ({}, {"display": "none"})


@callback(
    Output("catalog", "data"),
    Output("app-status", "children"), Output("app-status", "className"),
    Input("auto-refresh", "n_intervals"),
    State("catalog", "data"), State("app-status", "className"),
)
def load_catalog(n_intervals, previous_catalog=None, status_class=None):
    try:
        # Capture before querying so a concurrent write is detected on the next poll.
        token = get_change_token()
        if (previous_catalog and previous_catalog.get("database_token") == token
                and "error" not in (status_class or "")):
            raise PreventUpdate
        return storage_cache.get_catalog(), "", "status-banner"
    except (sqlite3.Error, OSError, pd.errors.DatabaseError, ValueError, TypeError, RuntimeError):
        logging.getLogger(__name__).exception("Could not read the storage database")
        message = (
            "Storage data could not be read. Keeping the current view and retrying automatically."
            if previous_catalog else "Storage data is not available yet. Retrying automatically."
        )
    if previous_catalog:
        return no_update, message, "status-banner status-banner--error"
    return None, message, "status-banner status-banner--error"


def prepare_dashboard(*, force=False):
    """Configure logging and warm caches before a server starts handling requests."""
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    logging.getLogger("dash_app.caching.storage").setLevel(logging.INFO)
    app.logger.propagate = False
    app.logger.addFilter(_hide_bind_url)

    # The parent warms caches once; the reloader child reuses them when valid.
    if force or os.environ.get("WERKZEUG_RUN_MAIN") != "true" or not storage_cache.latest_figures_ready():
        print("Preparing storage data…", flush=True)
        storage_cache.warm_storage_data()
        print("Preparing seasonality charts…", flush=True)
        storage_cache.warm_storage_figures()
        print("Dashboard caches ready.", flush=True)


def main():
    prepare_dashboard()
    debug = True
    use_reloader = True
    # Only the serving process runs the background refresh job.
    scheduler = (start_cache_jobs()
                 if not use_reloader or os.environ.get("WERKZEUG_RUN_MAIN") == "true"
                 else None)
    try:
        port = int(os.environ.get("PORT", "8050"))
        if os.environ.get("WERKZEUG_RUN_MAIN") != "true":
            print_startup_urls(port)
        app.run(host=os.environ.get("HOST", "0.0.0.0"), port=port, debug=debug, use_reloader=use_reloader)
    finally:
        if scheduler is not None:
            scheduler.shutdown(wait=False)


if __name__ == "__main__":
    main()
