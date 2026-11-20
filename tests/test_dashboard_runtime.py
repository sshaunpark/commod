"""Check dashboard startup, cache freshness, and refresh failure behavior."""

from contextlib import closing
import logging
import sqlite3
from types import SimpleNamespace

from dash import no_update
from dash.exceptions import PreventUpdate
from flask import Flask
from flask_caching import Cache
import pandas as pd
import pytest

from data.eia.natgas.storage import api
from data.eia.natgas.storage.scrape import EiaStorageScraper
from database import database
from database.schema import initialize_database
from dash_app import app as dashboard, gunicorn_config, jobs
from dash_app.analysis.storage import DEFAULT_SERIES
from dash_app.caching import backend, storage as storage_cache
from dash_app.pages import storage as page


@pytest.fixture
def cached_storage(tmp_path, monkeypatch):
    settings = {"DB_PATH": tmp_path / "main.db"}
    monkeypatch.setattr("database.database.read_config", lambda: settings)
    monkeypatch.setattr("database.schema.read_config", lambda: settings)
    initialize_database(EiaStorageScraper.config_path)
    rows = pd.DataFrame([
        {"series": series, "week_ending_date": pd.Timestamp(week).date(),
         "region": region, "storage_type": "all", "value": value, "units": "BCF"}
        for series, region, value in [
            (DEFAULT_SERIES, "Lower 48", 120.0),
            ("NW2_EPG0_SWO_R35_BCF", "Pacific", 20.0),
        ]
        for week in ("2025-01-03", "2026-01-02")
    ])
    database.upsert(rows, table_name="eia_natgas_storage")
    cache = Cache()
    monkeypatch.setattr(backend, "cache", cache)
    monkeypatch.setattr(storage_cache, "cache", cache)
    backend.init_cache(Flask(__name__), tmp_path / "cache")
    return SimpleNamespace(rows=rows, db_path=settings["DB_PATH"])


def test_warmed_views_need_no_additional_database_reads_or_chart_builds(cached_storage, monkeypatch):
    storage_cache.warm_storage_data()
    storage_cache.warm_storage_figures()

    def unexpected_work(*args, **kwargs):
        pytest.fail("A warmed default view should be served from cache.")

    monkeypatch.setattr(api, "get_storage", unexpected_work)
    monkeypatch.setattr(storage_cache, "seasonality_figure", unexpected_work)
    assert storage_cache.latest_figures_ready()
    initial = storage_cache.initial_storage()
    assert len(initial["catalog"]["series_options"]) == 2
    for option in initial["catalog"]["series_options"]:
        figure = storage_cache.get_figure(option["value"], [2025, 2026])
        assert [trace.name for trace in figure.data] == ["2025", "2026"]


def test_revisions_invalidate_current_cache_and_keep_historical_reads(cached_storage):
    storage_cache.warm_storage_data()
    storage_cache.warm_storage_figures()
    original_token = storage_cache.get_catalog()["database_token"]
    original_capture = api.list_vintages()[0]
    changed = cached_storage.rows.copy()
    changed.loc[changed["series"].eq(DEFAULT_SERIES), "value"] = 175.0
    database.upsert(changed, table_name="eia_natgas_storage")

    assert storage_cache.initial_storage() is None
    assert not storage_cache.latest_figures_ready()
    current = storage_cache.get_figure(DEFAULT_SERIES, [2026])
    previous = storage_cache.get_figure(DEFAULT_SERIES, [2026], as_of=original_capture)
    assert current.data[0].y[0] == 175.0
    assert previous.data[0].y[0] == 120.0
    assert storage_cache.get_catalog()["database_token"] != original_token


def test_failed_refresh_keeps_the_previous_complete_initial_view(cached_storage, monkeypatch):
    storage_cache.warm_storage_data()
    storage_cache.warm_storage_figures()
    original = storage_cache.initial_storage()

    def fail_build(*args, **kwargs):
        raise ValueError("Chart preparation failed")

    monkeypatch.setattr(storage_cache, "seasonality_figure", fail_build)
    with pytest.raises(ValueError, match="Chart preparation failed"):
        storage_cache.warm_storage_figures()
    preserved = storage_cache.initial_storage()
    assert preserved["catalog"] == original["catalog"]
    assert preserved["figure"].to_json() == original["figure"].to_json()


def test_concurrent_database_change_does_not_publish_a_mixed_figure(cached_storage, monkeypatch):
    storage_cache.warm_storage_data()
    token = database.get_change_token()
    original_builder = storage_cache.seasonality_figure

    def change_during_build(*args, **kwargs):
        figure = original_builder(*args, **kwargs)
        revised = cached_storage.rows.copy()
        revised["value"] += 1
        database.upsert(revised, table_name="eia_natgas_storage")
        return figure

    monkeypatch.setattr(storage_cache, "seasonality_figure", change_during_build)
    with pytest.raises(RuntimeError, match="database changed"):
        storage_cache.get_figure(DEFAULT_SERIES, [2026])
    assert storage_cache.cache.get(storage_cache._key(token, "figure", series=DEFAULT_SERIES, years=[2026])) is None


def test_change_token_detects_writes_still_in_the_wal(cached_storage):
    with closing(sqlite3.connect(cached_storage.db_path)) as connection:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        before = database.get_change_token()
        connection.execute("UPDATE eia_natgas_storage SET value = value + 1")
        connection.commit()
        assert cached_storage.db_path.with_name("main.db-wal").exists()
        assert database.get_change_token() != before


def test_change_token_does_not_create_an_absent_database(tmp_path, monkeypatch):
    absent = tmp_path / "absent.db"
    monkeypatch.setattr(database, "read_config", lambda: {"DB_PATH": absent})
    with pytest.raises(FileNotFoundError):
        database.get_change_token()
    assert not absent.exists()


@pytest.mark.parametrize(
    ("child", "ready", "warms", "schedules"),
    [(False, False, True, False), (True, True, False, True), (True, False, True, True)],
    ids=["reloader-parent", "warm-reloader-child", "cold-reloader-child"],
)
def test_startup_matches_reloader_cache_and_scheduler_ownership(
    monkeypatch, capsys, child, ready, warms, schedules,
):
    if child:
        monkeypatch.setenv("WERKZEUG_RUN_MAIN", "true")
    else:
        monkeypatch.delenv("WERKZEUG_RUN_MAIN", raising=False)
    monkeypatch.delenv("HOST", raising=False)
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("DASHBOARD_URL", raising=False)
    events = []
    run_options = {}
    monkeypatch.setattr(storage_cache, "latest_figures_ready", lambda: ready)
    monkeypatch.setattr(storage_cache, "warm_storage_data", lambda: events.append("data"))
    monkeypatch.setattr(storage_cache, "warm_storage_figures", lambda: events.append("figures"))
    monkeypatch.setattr(dashboard, "_network_ip", lambda: "192.0.2.10")

    def start_jobs():
        events.append("scheduler")
        return SimpleNamespace(shutdown=lambda **kwargs: events.append(("shutdown", kwargs)))

    def run(**kwargs):
        events.append("serve")
        run_options.update(kwargs)

    monkeypatch.setattr(dashboard, "start_cache_jobs", start_jobs)
    monkeypatch.setattr(dashboard.app, "run", run)
    dashboard.main()

    assert ("data" in events) == warms
    assert ("figures" in events) == warms
    assert ("scheduler" in events) == schedules
    if warms:
        assert events.index("data") < events.index("figures") < events.index("serve")
    if schedules:
        assert events[-1] == ("shutdown", {"wait": False})
    assert run_options == {"host": "0.0.0.0", "port": 8050, "debug": True, "use_reloader": True}
    output = capsys.readouterr().out
    assert ("Open locally: http://127.0.0.1:8050/" in output) == (not child)
    assert ("Network address: http://192.0.2.10:8050/" in output) == (not child)


def test_startup_log_filter_hides_the_bind_url_but_keeps_other_messages():
    bind = logging.LogRecord("dash", logging.INFO, "", 0, "Dash is running on http://0.0.0.0:8050/", (), None)
    other = logging.LogRecord("dash", logging.WARNING, "", 0, "A real warning", (), None)
    assert not dashboard._hide_bind_url(bind)
    assert dashboard._hide_bind_url(other)


def test_startup_urls_use_the_selected_port_and_host_network_address(monkeypatch, capsys):
    monkeypatch.delenv("DASHBOARD_URL", raising=False)
    monkeypatch.setattr(dashboard, "_network_ip", lambda: "192.0.2.10")
    dashboard.print_startup_urls(9050)
    assert capsys.readouterr().out == (
        "Open locally: http://127.0.0.1:9050/\n"
        "Network address: http://192.0.2.10:9050/\n"
    )


@pytest.mark.parametrize("browser_url", [None, "http://127.0.0.1:9050/"])
def test_container_urls_support_published_ports_without_advertising_container_ip(
    monkeypatch, capsys, browser_url,
):
    if browser_url:
        monkeypatch.setenv("DASHBOARD_URL", browser_url)
    else:
        monkeypatch.delenv("DASHBOARD_URL", raising=False)
    monkeypatch.setattr(dashboard, "_network_ip", lambda: pytest.fail("Do not advertise a container IP"))
    dashboard.print_startup_urls(8050, show_network_address=False)
    expected = f"Open dashboard: {browser_url}\n" if browser_url else "Open locally: http://127.0.0.1:8050/\n"
    assert capsys.readouterr().out == expected


def test_gunicorn_omits_startup_info_but_keeps_warnings_and_errors():
    logger = logging.Logger("startup-test")
    logger.setLevel(gunicorn_config.loglevel.upper())
    assert not logger.isEnabledFor(logging.INFO)
    assert logger.isEnabledFor(logging.WARNING)
    assert logger.isEnabledFor(logging.ERROR)


def test_production_worker_warms_before_starting_jobs_and_stops_them_on_exit(monkeypatch):
    events = []

    def prepare(*, force):
        assert force is True
        events.append("warm")

    def start_jobs():
        events.append("scheduler")
        return SimpleNamespace(shutdown=lambda **kwargs: events.append(("shutdown", kwargs)))

    monkeypatch.setattr(dashboard, "prepare_dashboard", prepare)
    monkeypatch.setattr(dashboard, "print_startup_urls", lambda port, **kwargs: events.append(("urls", port, kwargs)))
    monkeypatch.setattr(jobs, "start_cache_jobs", start_jobs)
    worker = SimpleNamespace(sockets=[SimpleNamespace(getsockname=lambda: ("0.0.0.0", 9050))])
    gunicorn_config.post_worker_init(worker)
    gunicorn_config.worker_exit(None, worker)
    assert events == [
        "warm", "scheduler", ("urls", 9050, {}),
        ("shutdown", {"wait": False}),
    ]


def test_production_worker_does_not_start_jobs_when_cache_warming_fails(monkeypatch):
    def fail_warming(**kwargs):
        raise OSError("Storage is unavailable")

    monkeypatch.setattr(dashboard, "prepare_dashboard", fail_warming)
    monkeypatch.setattr(jobs, "start_cache_jobs", lambda: pytest.fail("Jobs must wait for startup"))
    worker = SimpleNamespace()
    with pytest.raises(OSError, match="Storage is unavailable"):
        gunicorn_config.post_worker_init(worker)
    gunicorn_config.worker_exit(None, worker)


def test_background_refresh_has_one_coalescing_job_and_a_twenty_minute_interval():
    scheduler = jobs.start_cache_jobs()
    try:
        job = scheduler.get_job("dashboard-caches")
        assert len(scheduler.get_jobs()) == 1
        assert job.trigger.interval.total_seconds() == 20 * 60
        assert job.max_instances == 1
        assert job.coalesce is True
    finally:
        scheduler.shutdown(wait=False)


def test_unchanged_poll_skips_work_and_error_recovery_retries(cached_storage, monkeypatch):
    catalog = storage_cache.get_catalog()
    with pytest.raises(PreventUpdate):
        dashboard.load_catalog(1, catalog, "status-banner")

    def failed_read():
        raise OSError("Temporary read failure")

    monkeypatch.setattr(dashboard, "get_change_token", failed_read)
    failed, message, status = dashboard.load_catalog(2, catalog, "status-banner")
    assert failed is no_update
    assert "Keeping the current view" in message
    assert status == "status-banner status-banner--error"
    monkeypatch.setattr(dashboard, "get_change_token", lambda: catalog["database_token"])
    recovered, message, status = dashboard.load_catalog(3, catalog, status)
    assert recovered == catalog
    assert message == ""
    assert status == "status-banner"


def test_year_refresh_follows_default_window_and_preserves_custom_or_empty_selections():
    old = list(range(2021, 2027))
    catalog = {
        "series_options": [{"value": DEFAULT_SERIES, "label": "Lower 48"}],
        "default_series": DEFAULT_SERIES,
        "years": [*old, 2027], "default_years": list(range(2022, 2028)),
    }
    options = [{"value": year} for year in old]
    assert page.update_controls(catalog, DEFAULT_SERIES, old, options)[-1] == list(range(2022, 2028))
    assert page.update_controls(catalog, DEFAULT_SERIES, [2022, 2024], options)[-1] == [2022, 2024]
    assert page.update_controls(catalog, DEFAULT_SERIES, [], options)[-1] == []


def test_chart_read_failure_preserves_the_existing_figure(cached_storage, monkeypatch):
    catalog = storage_cache.get_catalog()

    def failed_read(*args, **kwargs):
        raise OSError("Temporary cache failure")

    monkeypatch.setattr(storage_cache, "get_figure", failed_read)
    figure, caption, message, status = page.update_chart(DEFAULT_SERIES, [2026], catalog)
    assert figure is no_update
    assert caption is no_update
    assert "Keeping the current chart" in message
    assert status == "status-banner status-banner--error"
