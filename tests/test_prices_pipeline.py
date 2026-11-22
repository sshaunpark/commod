"""Verify real-price ingestion with synthetic test fixtures and no live requests."""

from contextlib import closing
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest
import yaml

from data.eia.natgas.prices import api, scrape as provider
from database.schema import initialize_database


@pytest.fixture
def prices(tmp_path, monkeypatch):
    monkeypatch.setenv("EIA_API_KEY", "test-only-key")
    settings = {"RAW_DATA_DIR": tmp_path / "raw", "DB_PATH": tmp_path / "main.db"}
    settings["RAW_DATA_DIR"].mkdir()
    for target in ("system.etl.scrape.read_config", "database.schema.read_config", "database.database.read_config"):
        monkeypatch.setattr(target, lambda: settings)
    config = yaml.safe_load(Path(provider.__file__).with_name("config.yaml").read_text())
    config.update(start_date="2014-04-07", end_date="2014-04-08", page_size=2, api_key="test-only-key")
    config_path = tmp_path / "prices.yaml"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False))
    monkeypatch.setattr(provider.EiaPricesScraper, "config_path", config_path)
    initialize_database(config_path)
    return SimpleNamespace(**settings, config=config, config_path=config_path, scraper=provider.EiaPricesScraper())


@pytest.fixture
def observations():
    return [{"period": day, "series": f"RNGC{number}", "value": str(4 + number / 10), "units": "$/MMBTU"}
            for day in ("2014-04-07", "2014-04-08") for number in (1, 2, 3, 4)]


@pytest.fixture
def download(monkeypatch):
    def install(rows, *, total=None, frequency="daily", echo=False):
        ordered = sorted(deepcopy(rows), key=lambda row: (row["period"], row["series"]))
        requests = []

        def respond(request, **kwargs):
            requests.append(request)
            query = parse_qs(urlsplit(request.full_url).query)
            offset, size = int(query["offset"][0]), int(query["length"][0])
            assert offset <= len(ordered)
            page = {"response": {"total": str(len(ordered) if total is None else total),
                                 "frequency": frequency, "data": ordered[offset:offset + size]}}
            if echo:
                page["request"] = {"api_key": "test-only-key", "url": "source?api_key=test-only-key"}
            return BytesIO(json.dumps(page).encode())

        monkeypatch.setattr(provider, "urlopen", respond)
        return requests
    return install


def versions(prices):
    with closing(sqlite3.connect(prices.DB_PATH)) as connection:
        return connection.execute("SELECT * FROM eia_natgas_prices ORDER BY trade_date, contract").fetchall()


def test_paginated_ingest_archives_raw_without_credentials_and_reads_original_prices(prices, download, observations):
    observations[0]["value"] = "4.123"
    observations[-1]["value"] = None
    requests = download(observations, echo=True)
    assert prices.scraper.run() == 8
    data = api.get_prices()
    assert data.columns.tolist() == ["trade_date", "contract", "value"]
    assert data["contract"].tolist() == ["NGK14", "NGM14", "NGN14", "NGQ14"] * 2
    with closing(sqlite3.connect(prices.DB_PATH)) as connection:
        assert [row[1] for row in connection.execute("PRAGMA table_info(eia_natgas_prices)")] == [
            "trade_date", "contract", "value",
        ]
    assert data["value"].iloc[0] == 4.123
    assert pd.isna(data["value"].iloc[-1])
    assert len(requests) == 4
    for request in requests:
        query = parse_qs(urlsplit(request.full_url).query)
        assert query["frequency"] == ["daily"]
        assert query["start"] == ["2014-04-07"] and query["end"] == ["2014-04-08"]
        assert set(query["facets[series][]"]) == {"RNGC1", "RNGC2", "RNGC3", "RNGC4"}
        assert query["sort[1][column]"] == ["series"]
    raw = list(prices.RAW_DATA_DIR.glob("*.json"))
    assert len(raw) == 1
    assert b"test-only-key" not in raw[0].read_bytes()
    assert b"[REDACTED]" in raw[0].read_bytes()


def test_unchanged_download_skips_and_revised_price_updates_only_its_contract(prices, download, observations):
    download(observations)
    prices.scraper.run()
    assert prices.scraper.run() is None
    assert len(versions(prices)) == 8
    observations[0]["value"] = "4.999"
    download(observations)
    assert prices.scraper.run() == 8
    assert len(versions(prices)) == 8
    assert api.get_prices("NGK14", end_date="2014-04-07")["value"].tolist() == [4.999]
    assert api.get_prices(["NGN14", "NGQ14"], end_date="2014-04-07")["value"].tolist() == [4.3, 4.4]
    assert len(list(prices.RAW_DATA_DIR.glob("*.json"))) == 2
    assert api.get_prices([]).empty


@pytest.mark.parametrize("field,value", [("value", "bad"), ("value", "NaN"), ("value", "inf"),
                                         ("value", True), ("units", "BCF"), ("period", "2014-04-12")])
def test_bad_source_snapshot_leaves_existing_prices_intact(prices, download, observations, field, value):
    download(observations)
    prices.scraper.run()
    before = versions(prices)
    observations[0][field] = value
    download(observations)
    with pytest.raises(ValueError):
        prices.scraper.run()
    assert versions(prices) == before
    assert len(list(prices.RAW_DATA_DIR.glob("*.json"))) == 1


@pytest.mark.parametrize("failure", ["missing-leg", "duplicate", "truncated", "weekly", "empty"])
def test_partial_or_wrong_frequency_download_cannot_publish(prices, download, observations, failure):
    download(observations)
    prices.scraper.run()
    before = versions(prices)
    changed = deepcopy(observations)
    total, frequency = None, "daily"
    if failure == "missing-leg":
        changed.pop()
    elif failure == "duplicate":
        changed.append(deepcopy(changed[0]))
    elif failure == "truncated":
        total = 9
    elif failure == "weekly":
        frequency = "weekly"
    else:
        changed = []
    download(changed, total=total, frequency=frequency)
    with pytest.raises(ValueError):
        prices.scraper.run()
    assert versions(prices) == before


def test_requested_history_cannot_silently_shrink(prices, download, observations):
    prices.config["end_date"] = "2014-05-08"
    prices.config_path.write_text(yaml.safe_dump(prices.config))
    scraper = provider.EiaPricesScraper()
    download(observations)
    with pytest.raises(ValueError, match="span the requested history"):
        scraper.run()
    assert versions(prices) == []


def test_future_end_date_is_rejected_before_download(prices):
    prices.config["end_date"] = "2026-11-21"
    prices.config_path.write_text(yaml.safe_dump(prices.config))
    with pytest.raises(ValueError, match="stop on 2024-04-05"):
        provider.EiaPricesScraper()


def test_http_failure_does_not_expose_key(prices, monkeypatch):
    def fail(request, **kwargs):
        raise HTTPError(request.full_url, 403, "forbidden", None, None)
    monkeypatch.setattr(provider, "urlopen", fail)
    with pytest.raises(RuntimeError) as error:
        prices.scraper.get_raw()
    assert "test-only-key" not in str(error.value)
    assert "HTTP 403" in str(error.value)


def test_main_rebuilds_missing_table_even_if_raw_is_unchanged(prices, download, observations):
    download(observations)
    prices.scraper.run()
    with closing(sqlite3.connect(prices.DB_PATH)) as connection:
        connection.execute("DROP TABLE eia_natgas_prices")
        connection.commit()
    provider.main()
    assert len(api.get_prices()) == 8


@pytest.mark.parametrize("filters", [{"contracts": "NG2"}, {"contracts": "NGI24"},
                                     {"contracts": ["NGG24", None]}, {"start_date": "NaT"},
                                     {"start_date": "2014-04-08", "end_date": "2014-04-07"}])
def test_reader_rejects_invalid_filters(prices, filters):
    with pytest.raises(ValueError):
        api.get_prices(**filters)


def test_unsupported_calendar_history_is_rejected(prices):
    prices.config["start_date"] = "2010-01-01"
    prices.config_path.write_text(yaml.safe_dump(prices.config))
    with pytest.raises(ValueError, match="calendar starts on 2014-04-06"):
        provider.EiaPricesScraper()


def test_rollover_preserves_prices_while_relabeling_each_rank(prices, download):
    prices.config.update(start_date="2024-03-26", end_date="2024-03-27")
    prices.config_path.write_text(yaml.safe_dump(prices.config))
    # Real EIA prices around the Good Friday expiration week, not a strategy.
    rows = [
        {"period": day, "series": f"RNGC{rank}", "value": str(value), "units": "$/MMBTU"}
        for day, values in (("2024-03-26", (1.575, 1.788, 2.016, 2.339)),
                            ("2024-03-27", (1.718, 1.953, 2.293, 2.392)))
        for rank, value in zip((1, 2, 3, 4), values)
    ]
    download(rows)
    provider.main()
    data = api.get_prices()
    assert data["contract"].tolist() == [
        "NGJ24", "NGK24", "NGM24", "NGN24", "NGK24", "NGM24", "NGN24", "NGQ24",
    ]
    assert data["value"].tolist() == [float(row["value"]) for row in rows]
