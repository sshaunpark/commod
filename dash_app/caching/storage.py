"""Storage snapshots and completed seasonality figures, keyed by database version."""

from datetime import datetime, timezone
import json
import logging
from threading import RLock

import pandas as pd

from data.eia.natgas.storage import api
from database.database import get_change_token
from dash_app.analysis.storage import DEFAULT_SERIES, available_years, series_options
from dash_app.caching.backend import cache
from dash_app.charts.storage import seasonality_figure
from utilities.hash import compute_hash


_lock = RLock()
_VERSION = "v2"  # Bump when cached data or figure presentation changes.
_LATEST_KEY = f"storage:{_VERSION}:latest"
logger = logging.getLogger(__name__)


def _key(token, kind, as_of=None, series=None, years=None):
    cutoff = None
    if as_of is not None:
        timestamp = pd.Timestamp(as_of)
        if pd.isna(timestamp) or timestamp.tzinfo is None:
            raise ValueError("as_of must include a timezone.")
        cutoff = timestamp.tz_convert("UTC").floor("us").isoformat(timespec="microseconds")
    selected_years = sorted(set(years or []))
    digest = compute_hash(json.dumps([token, cutoff, series, selected_years], separators=(",", ":")))
    return f"storage:{_VERSION}:{kind}:{digest}"


def _store(key, value):
    if not cache.set(key, value):
        raise OSError("Could not write the storage dashboard cache.")


def _check_token(token):
    if get_change_token() != token:
        raise RuntimeError("The database changed while preparing storage data. Please retry.")


def _prepare_data(as_of=None):
    data = api.get_storage(as_of=as_of)
    if data.empty:
        raise ValueError("No captured storage observations are available.")
    return data


def _catalog(data, token, as_of=None):
    options = series_options(data)
    years = available_years(data)
    default = DEFAULT_SERIES if any(option["value"] == DEFAULT_SERIES for option in options) else options[0]["value"]
    return {
        "database_token": token, "as_of": as_of,
        "series_options": options, "years": years,
        "default_series": default, "default_years": years[-6:],
        "latest_weeks": {
            series: pd.Timestamp(week).date().isoformat()
            for series, week in data.groupby("series")["week_ending_date"].max().items()
        },
        "refreshed_at": datetime.now(timezone.utc).isoformat(),
    }


def get_storage_data(as_of=None):
    """Read a database version once, then reuse its stored DataFrame."""
    token = get_change_token()
    key = _key(token, "data", as_of)
    data = cache.get(key)
    if data is not None:
        return data
    with _lock:
        data = cache.get(key)
        if data is None:
            data = _prepare_data(as_of)
            _check_token(token)
            _store(key, data)
        return data


def get_catalog(as_of=None):
    token = get_change_token()
    key = _key(token, "catalog", as_of)
    catalog = cache.get(key)
    if catalog is not None:
        return catalog
    with _lock:
        catalog = cache.get(key)
        if catalog is None:
            catalog = _catalog(get_storage_data(as_of), token, as_of)
            _check_token(token)
            _store(key, catalog)
        return catalog


def get_figure(series, years, as_of=None):
    """Return a finished figure, rebuilding only for a cache miss or changed data."""
    token = get_change_token()
    key = _key(token, "figure", as_of, series, years)
    figure = cache.get(key)
    if figure is not None:
        return figure
    with _lock:
        figure = cache.get(key)
        if figure is None:
            figure = seasonality_figure(get_storage_data(as_of), series, years)
            _check_token(token)
            _store(key, figure)
        return figure


def warm_storage_data():
    """Refresh the current dataset and selector metadata before serving."""
    with _lock:
        token = get_change_token()
        data = _prepare_data()
        catalog = _catalog(data, token)
        _check_token(token)
        _store(_key(token, "data"), data)
        _store(_key(token, "catalog"), catalog)
        logger.info("Storage data cache refreshed (%s series)", len(catalog["series_options"]))


def warm_storage_figures():
    """Build each series' default chart before publishing the initial-view index."""
    with _lock:
        token = get_change_token()
        data = get_storage_data()
        catalog = get_catalog()
        years = catalog["default_years"]
        figures = {
            _key(token, "figure", series=option["value"], years=years):
                seasonality_figure(data, option["value"], years)
            for option in catalog["series_options"]
        }
        _check_token(token)
        for key, figure in figures.items():
            _store(key, figure)
        _store(_LATEST_KEY, {
            "token": token, "catalog_key": _key(token, "catalog"),
            "data_key": _key(token, "data"), "figure_keys": list(figures),
            "default_figure_key": _key(token, "figure", series=catalog["default_series"], years=years),
        })
        logger.info("Seasonality chart cache refreshed (%s series)", len(figures))


def latest_figures_ready():
    """Allow a debug-reloader child to reuse the parent's warmed files."""
    index = cache.get(_LATEST_KEY)
    return bool(
        index and index["token"] == get_change_token()
        and cache.get(index["data_key"]) is not None
        and cache.get(index["catalog_key"]) is not None
        and all(cache.get(key) is not None for key in index["figure_keys"])
    )


def initial_storage():
    """Seed a browser session from prepared files, without SQL reads or calculations."""
    index = cache.get(_LATEST_KEY)
    if not index or index["token"] != get_change_token():
        return None
    catalog = cache.get(index["catalog_key"])
    figure = cache.get(index["default_figure_key"])
    if catalog is None or figure is None or index["token"] != get_change_token():
        return None
    return {"catalog": catalog, "figure": figure}
