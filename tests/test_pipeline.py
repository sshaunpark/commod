"""Exercise acquisition, raw retention, and temporal reads without live EIA calls."""

from contextlib import closing
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest
import yaml

from data.eia.natgas.storage import api, scrape as provider
from database.schema import initialize_database


SERIES = {
    "NW2_EPG0_SWO_R48_BCF": ("Lower 48", "all"),
    "NW2_EPG0_SWO_R31_BCF": ("East", "all"),
    "NW2_EPG0_SWO_R32_BCF": ("Midwest", "all"),
    "NW2_EPG0_SWO_R34_BCF": ("Mountain", "all"),
    "NW2_EPG0_SWO_R35_BCF": ("Pacific", "all"),
    "NW2_EPG0_SWO_R33_BCF": ("South Central", "all"),
    "NW2_EPG0_SSO_R33_BCF": ("South Central", "salt"),
    "NW2_EPG0_SNO_R33_BCF": ("South Central", "nonsalt"),
}
LOWER_48 = "NW2_EPG0_SWO_R48_BCF"


@pytest.fixture
def observations():
    rows = []
    for week, increment in (("2026-11-06", 0), ("2026-11-13", 10)):
        for index, (series, (region, storage_type)) in enumerate(SERIES.items()):
            rows.append({
                "period": week,
                "duoarea": series.split("_")[-2],
                "area-name": region,
                "product": "EPG0",
                "product-name": "Natural Gas",
                "process": {"all": "SWO", "salt": "SSO", "nonsalt": "SNO"}[storage_type],
                "process-name": "Underground Storage - Working Gas",
                "series": series,
                "series-description": f"{region} working gas",
                "value": str(100 + index + increment),
                "units": "BCF",
            })
    return rows


@pytest.fixture
def storage(tmp_path, monkeypatch):
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    db_path = tmp_path / "main.db"

    source_config = Path(provider.__file__).with_name("config.yaml")
    config = yaml.safe_load(source_config.read_text(encoding="utf-8"))
    config.update(start_date="2026-11-06", page_size=3, api_key="unit-test-placeholder")
    config_path = tmp_path / "storage.yaml"
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")

    settings = {"RAW_DATA_DIR": raw_dir, "DB_PATH": db_path}
    for target in (
        "system.etl.scrape.read_config",
        "database.database.read_config",
        "database.schema.read_config",
    ):
        monkeypatch.setattr(target, lambda: settings)
    monkeypatch.setattr(provider.EiaStorageScraper, "config_path", config_path)
    initialize_database(config_path)
    return SimpleNamespace(raw_dir=raw_dir, db_path=db_path, scraper=provider.EiaStorageScraper())


@pytest.fixture
def download(monkeypatch):
    """Install a paginated HTTP response and return the captured requests."""
    def install(rows, *, total=None):
        ordered = sorted(deepcopy(rows), key=lambda row: (row["period"], row["series"]))
        reported_total = len(ordered) if total is None else total
        requests = []

        def respond(request, *args, **kwargs):
            requests.append(request)
            query = parse_qs(urlsplit(request.full_url).query)
            offset = int(query.get("offset", ["0"])[0])
            length = int(query.get("length", ["5000"])[0])
            assert offset <= len(ordered) + length, "Pagination continued after the source stopped returning records."
            payload = {
                "response": {
                    "total": str(reported_total),
                    "frequency": "weekly",
                    "dateFormat": "YYYY-MM-DD",
                    "data": ordered[offset:offset + length],
                }
            }
            return BytesIO(json.dumps(payload).encode("utf-8"))

        monkeypatch.setattr(provider, "urlopen", respond)
        return requests

    return install


def stored_versions(storage):
    with closing(sqlite3.connect(storage.db_path)) as connection:
        return connection.execute(
            "SELECT week_ending_date, series, region, storage_type, value, units, "
            "valid_from, valid_to FROM eia_natgas_storage "
            "ORDER BY week_ending_date, series, valid_from"
        ).fetchall()


def snapshots(storage):
    return sorted(storage.raw_dir.glob("*.json"))


def test_complete_ingest_preserves_source_values_and_storage_subdivisions(storage, download, observations):
    observations[0]["value"] = "100.25"
    observations[-1]["value"] = None
    download(observations)
    assert storage.scraper.run() == 16

    current = api.get_storage()
    assert len(current) == 16
    assert set(current["units"]) == {"BCF"}
    assert current["valid_to"].isna().all()
    for series, (region, storage_type) in SERIES.items():
        selected = current.loc[current["series"].eq(series)]
        assert set(selected["region"]) == {region}
        assert set(selected["storage_type"]) == {storage_type}
    missing = current.loc[
        current["series"].eq(observations[-1]["series"])
        & current["week_ending_date"].eq(pd.Timestamp("2026-11-13")), "value"
    ]
    assert pd.isna(missing.iloc[0])
    assert 100.25 in current["value"].tolist()
    assert len(snapshots(storage)) == 1
    assert not list(storage.raw_dir.glob("*.pending"))


def test_identical_download_skips_without_new_versions_or_snapshots(storage, download, observations):
    download(observations)
    storage.scraper.run()
    before = stored_versions(storage)
    raw_before = snapshots(storage)

    assert storage.scraper.run() is None
    assert stored_versions(storage) == before
    assert snapshots(storage) == raw_before


def test_revision_changes_only_one_observation_and_retains_as_of_reads(storage, download, observations):
    download(observations)
    storage.scraper.run()
    original_capture = api.list_vintages()[0]
    changed = deepcopy(observations)
    revised = next(row for row in changed if row["series"] == LOWER_48
                   and row["period"] == "2026-11-13")
    revised["value"] = "125.5"
    download(changed)
    storage.scraper.run()

    versions = stored_versions(storage)
    assert len(versions) == 17
    history = [row for row in versions if row[0] == "2026-11-13" and row[1] == LOWER_48]
    assert [row[4] for row in history] == [110.0, 125.5]
    assert history[0][7] == history[1][6]
    assert history[1][7] is None
    assert len(api.list_vintages()) == 2

    filters = {"series": LOWER_48, "start_date": "2026-11-13", "end_date": "2026-11-13"}
    assert api.get_storage(**filters)["value"].tolist() == [125.5]
    assert api.get_storage(**filters, as_of=original_capture)["value"].tolist() == [110.0]
    assert api.get_storage(**filters, as_of=history[1][6])["value"].tolist() == [125.5]
    assert api.get_storage(as_of="2000-01-01T00:00:00+00:00").empty


@pytest.mark.parametrize(
    ("field", "invalid"),
    [("value", "invalid"), ("value", "-1"), ("units", "MMcf")],
    ids=["nonnumeric-value", "negative-value", "unexpected-units"],
)
def test_invalid_observations_preserve_prior_database_and_pending_evidence(
    storage, download, observations, field, invalid,
):
    download(observations)
    storage.scraper.run()
    before = stored_versions(storage)
    successful = snapshots(storage)
    observations[0][field] = invalid
    download(observations)

    with pytest.raises(ValueError):
        storage.scraper.run()
    assert stored_versions(storage) == before
    assert snapshots(storage) == successful
    assert list(storage.raw_dir.glob("*.pending"))


def test_incomplete_week_is_rejected_before_any_observation_is_written(storage, download, observations):
    download(observations)
    storage.scraper.run()
    before = stored_versions(storage)
    download(observations[:-1])

    with pytest.raises(ValueError):
        storage.scraper.run()
    assert stored_versions(storage) == before
    assert len(snapshots(storage)) == 1
    assert list(storage.raw_dir.glob("*.pending"))


@pytest.mark.parametrize("duplicate", [False, True], ids=["truncated-page", "duplicate-observation"])
def test_truncated_or_duplicate_pages_do_not_publish_a_partial_refresh(storage, download, observations, duplicate):
    download(observations)
    storage.scraper.run()
    before = stored_versions(storage)
    if duplicate:
        observations.append(deepcopy(observations[0]))
    download(observations, total=17)

    with pytest.raises(ValueError):
        storage.scraper.run()
    assert stored_versions(storage) == before
    assert len(snapshots(storage)) == 1
    assert not list(storage.raw_dir.glob("*.pending"))


def test_malformed_http_json_leaves_last_successful_capture_intact(storage, download, observations, monkeypatch):
    download(observations)
    storage.scraper.run()
    before = stored_versions(storage)
    monkeypatch.setattr(provider, "urlopen", lambda *args, **kwargs: BytesIO(b'{"response":'))

    with pytest.raises(json.JSONDecodeError, match="line 1 column 13"):
        storage.scraper.run()
    assert stored_versions(storage) == before
    assert len(snapshots(storage)) == 1
    assert not list(storage.raw_dir.glob("*.pending"))


def test_pagination_keeps_all_records_in_a_deterministic_capture(storage, download, observations):
    requests = download(list(reversed(observations)))
    first = storage.scraper.get_raw()
    second = storage.scraper.get_raw()

    assert first == second
    assert len(requests) > 2
    data = storage.scraper.process_data(first)
    storage.scraper.validate(data)
    keys = list(zip(data["week_ending_date"], data["series"]))
    assert len(keys) == 16
    assert len(set(keys)) == 16
    assert keys == sorted(keys)
    for request in requests:
        query = parse_qs(urlsplit(request.full_url).query)
        assert query["sort[0][column]"] == ["period"]
        assert query["sort[0][direction]"] == ["asc"]
        assert query["sort[1][column]"] == ["series"]
        assert query["sort[1][direction]"] == ["asc"]
    assert stored_versions(storage) == []


def test_main_rebuilds_database_when_an_identical_raw_capture_exists(storage, download, observations, capsys):
    download(observations)
    storage.scraper.run()
    expected = api.get_storage()[["week_ending_date", "series", "value"]]
    storage.db_path.unlink()

    provider.main()

    rebuilt = api.get_storage()[["week_ending_date", "series", "value"]]
    pd.testing.assert_frame_equal(rebuilt, expected)
    assert "Loaded 16 rows" in capsys.readouterr().out
