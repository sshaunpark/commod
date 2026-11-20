"""Capture complete EIA weekly storage history and normalize its observations."""

import argparse
from datetime import date
import json
import math
import os
from pathlib import Path
import re
from typing import ClassVar
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pandas as pd
from dotenv import dotenv_values
import yaml

from database.schema import initialize_database
from system.etl.scrape import BaseScraper


_COLUMNS = ["week_ending_date", "series", "region", "storage_type", "value", "units"]
_MISSING_VALUES = {"", "-", "--", "NA", "N/A", "(NA)", "W", "(W)", "NM", "(NM)", "(S)"}


def _page_data(page):
    if not isinstance(page, dict) or "error" in page:
        raise ValueError("EIA did not return a successful storage response.")
    response = page.get("response")
    if not isinstance(response, dict) or not isinstance(response.get("data"), list):
        raise ValueError("EIA returned an invalid storage response.")
    total = response.get("total")
    if isinstance(total, bool) or not isinstance(total, (str, int)) or not str(total).isdigit():
        raise ValueError("EIA did not return a valid observation count.")
    if response.get("frequency", "weekly") != "weekly":
        raise ValueError("EIA returned an unexpected observation frequency.")
    return response["data"], int(total)


def _redact_credentials(value, api_key):
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if key.lower().replace("-", "_") in {"api_key", "apikey"}
            else _redact_credentials(item, api_key)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_credentials(item, api_key) for item in value]
    return value.replace(api_key, "[REDACTED]") if isinstance(value, str) else value


def _numeric_value(value):
    if value is None or isinstance(value, str) and value.strip().upper() in _MISSING_VALUES:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("EIA returned a nonnumeric storage value.")
    try:
        number = float(value)
    except (ValueError, OverflowError):
        raise ValueError("EIA returned a nonnumeric storage value.") from None
    if not math.isfinite(number):
        raise ValueError("EIA returned a nonfinite storage value.")
    return number


class EiaStorageScraper(BaseScraper):
    table_name: ClassVar[str] = "eia_natgas_storage"
    raw_file_extension: ClassVar[str] = "json"
    config_path: ClassVar[Path] = Path(__file__).with_name("config.yaml")

    def __init__(self):
        super().__init__()
        with self.config_path.open(encoding="utf-8") as file:
            self.config = yaml.safe_load(file)
        if not isinstance(self.config, dict) or self.config.get("table_name") != self.table_name:
            raise ValueError("The storage source configuration is invalid.")
        if not isinstance(self.config.get("series"), dict) or len(self.config["series"]) != 8:
            raise ValueError("Configure all eight weekly storage series.")

    def get_raw(self) -> bytes:
        api_key = (os.environ.get("EIA_API_KEY") or self.config.get("api_key")
                   or dotenv_values(Path(__file__).resolve().parents[4] / ".env").get("EIA_API_KEY"))
        if not isinstance(api_key, str) or not api_key.strip() or api_key == "REPLACE_WITH_API_KEY":
            raise ValueError("Set EIA_API_KEY in the environment or the local .env file.")
        page_size = self.config.get("page_size")
        if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= 5000:
            raise ValueError("The EIA page size must be an integer from 1 to 5000.")
        pages, seen = [], set()
        offset, expected_total, last_key = 0, None, None
        while expected_total is None or offset < expected_total:
            params = [
                ("api_key", api_key), ("frequency", "weekly"), ("data[0]", "value"),
                ("start", str(self.config["start_date"])),
                ("sort[0][column]", "period"), ("sort[0][direction]", "asc"),
                ("sort[1][column]", "series"), ("sort[1][direction]", "asc"),
                ("offset", offset), ("length", page_size),
                *[("facets[series][]", series) for series in self.config["series"]],
            ]
            request = Request(
                self.config["source_url"] + "?" + urlencode(params),
                headers={"Accept": "application/json", "User-Agent": "commod/0.1.0"},
            )
            try:
                with urlopen(request, timeout=120) as response:
                    page_text = response.read().decode("utf-8")
            except HTTPError as error:
                raise RuntimeError(f"EIA storage request failed (HTTP {error.code}).") from None
            except (URLError, TimeoutError, OSError):
                raise RuntimeError("EIA storage request failed; check connectivity and retry.") from None
            except UnicodeDecodeError:
                raise ValueError("EIA returned a response that is not UTF-8 JSON.") from None
            try:
                page = json.loads(page_text)
            except json.JSONDecodeError:
                raise ValueError("EIA returned invalid JSON.") from None
            rows, total = _page_data(page)
            if expected_total is None:
                expected_total = total
                if total == 0:
                    raise ValueError("EIA returned no weekly storage observations.")
            if total != expected_total:
                raise ValueError("EIA observation count changed during pagination; retry the capture.")
            if len(rows) != min(page_size, expected_total - offset):
                raise ValueError("EIA returned an incomplete storage page.")
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("period"), str) or not isinstance(row.get("series"), str):
                    raise ValueError("EIA returned an invalid storage observation.")
                key = (row["period"], row["series"])
                if key in seen:
                    raise ValueError("EIA returned duplicate storage observations.")
                if last_key is not None and key <= last_key:
                    raise ValueError("EIA storage observations are not in the requested order.")
                seen.add(key)
                last_key = key
            sanitized = _redact_credentials(page, api_key)
            # Keep exact source text unless it contains an echoed credential.
            pages.append(page_text if sanitized == page else json.dumps(sanitized, sort_keys=True, separators=(",", ":")))
            offset += len(rows)
        return json.dumps({"pages": pages}, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def process_data(self, raw_data: bytes) -> pd.DataFrame:
        try:
            capture = json.loads(raw_data)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("The raw storage capture is not valid JSON.") from None
        if not isinstance(capture, dict) or not isinstance(capture.get("pages"), list) or not capture["pages"]:
            raise ValueError("The raw storage capture has no response pages.")
        observations = []
        for stored_page in capture["pages"]:
            try:
                page = json.loads(stored_page) if isinstance(stored_page, str) else stored_page
            except json.JSONDecodeError:
                raise ValueError("A raw storage response page is not valid JSON.") from None
            rows, _ = _page_data(page)
            for row in rows:
                if not isinstance(row, dict) or not {"period", "series", "value", "units"}.issubset(row):
                    raise ValueError("EIA storage observations are missing required fields.")
                series = row["series"]
                if not isinstance(series, str) or series not in self.config["series"]:
                    raise ValueError("EIA returned an unconfigured storage series.")
                period = row["period"]
                if not isinstance(period, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", period):
                    raise ValueError("EIA returned an invalid week-ending date.")
                try:
                    week = date.fromisoformat(period)
                except ValueError:
                    raise ValueError("EIA returned an invalid week-ending date.") from None
                labels = self.config["series"][series]
                observations.append({
                    "week_ending_date": week, "series": series,
                    "region": labels["region"], "storage_type": labels["storage_type"],
                    "value": _numeric_value(row["value"]), "units": row["units"],
                })
        data = pd.DataFrame(observations, columns=_COLUMNS)
        data["value"] = data["value"].astype("float64")
        return data.sort_values(["week_ending_date", "series"]).reset_index(drop=True)

    def validate(self, data: pd.DataFrame) -> None:
        if data.empty or not data.columns.is_unique or set(data.columns) != set(_COLUMNS):
            raise ValueError("The storage data must contain the expected observation columns and rows.")
        if data.drop(columns="value").isna().any().any():
            raise ValueError("Storage observation identifiers and units cannot be missing.")
        if set(data["series"]) != set(self.config["series"]):
            raise ValueError("The storage capture must contain all eight configured series.")
        if data.duplicated(["series", "week_ending_date"]).any():
            raise ValueError("The storage capture contains duplicate series and week observations.")
        if not data["units"].eq("BCF").all():
            raise ValueError("Storage observations must use BCF units.")
        weeks = pd.to_datetime(data["week_ending_date"])
        start = pd.Timestamp(self.config["start_date"])
        if not weeks.dt.day_of_week.eq(4).all() or weeks.lt(start).any():
            raise ValueError("Storage observations must use Friday dates on or after the configured start date.")
        expected_weeks = pd.date_range(start=start, end=weeks.max(), freq="W-FRI")
        if set(weeks) != set(expected_weeks) or not data.groupby("week_ending_date")["series"].nunique().eq(8).all():
            raise ValueError("The storage capture must contain all eight series for every reporting week.")
        values = data["value"].dropna()
        if not values.map(lambda value: math.isfinite(value) and value >= 0).all():
            raise ValueError("Storage values must be finite nonnegative numbers or missing.")
        for series, labels in self.config["series"].items():
            rows = data.loc[data["series"].eq(series)]
            if not rows["region"].eq(labels["region"]).all() or not rows["storage_type"].eq(labels["storage_type"]).all():
                raise ValueError("Storage observations do not match their configured region and type.")


def main(*, force: bool = False) -> None:
    created = initialize_database(EiaStorageScraper.config_path)
    rows = EiaStorageScraper().run(force=created or force)
    if rows is None:
        print("Raw data unchanged; skipped processing.")
    else:
        print(f"Loaded {rows:,} rows into {EiaStorageScraper.table_name}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Capture EIA weekly natural gas storage history.")
    parser.add_argument("--force", action="store_true", help="Process the source even when its raw data is unchanged.")
    main(force=parser.parse_args().force)
