"""Capture complete EIA weekly storage history and normalize its observations."""

import argparse
from datetime import date
from pathlib import Path
from typing import ClassVar
from urllib.request import urlopen

import pandas as pd
import yaml

from data.eia.client import _numeric_value, download_series, read_capture
from database.schema import initialize_database
from system.etl.scrape import BaseScraper


_COLUMNS = ["week_ending_date", "series", "region", "storage_type", "value", "units"]


class EiaStorageScraper(BaseScraper):
    table_name: ClassVar[str] = "eia_natgas_storage"
    raw_file_extension: ClassVar[str] = "json"
    config_path: ClassVar[Path] = Path(__file__).with_name("config.yaml")

    def __init__(self):
        super().__init__()
        self.config = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        if self.config["table_name"] != self.table_name:
            raise ValueError("The storage source configuration is invalid.")
        if len(self.config["series"]) != 8:
            raise ValueError("Configure all eight weekly storage series.")

    def get_raw(self) -> bytes:
        return download_series(self.config, frequency="weekly", open_url=urlopen)

    def process_data(self, raw_data: bytes) -> pd.DataFrame:
        observations = [{
            "week_ending_date": date.fromisoformat(row["period"]),
            "series": row["series"],
            **self.config["series"][row["series"]],
            "value": _numeric_value(row["value"]),
            "units": row["units"],
        } for row in read_capture(raw_data)]
        data = pd.DataFrame(observations, columns=_COLUMNS).astype({"value": "float64"})
        return data.sort_values(["week_ending_date", "series"]).reset_index(drop=True)

    def validate(self, data: pd.DataFrame) -> None:
        if (data.empty or data.duplicated(["series", "week_ending_date"]).any()
                or not data.groupby("week_ending_date")["series"].nunique().eq(8).all()):
            raise ValueError("Each reporting week must contain all eight storage series exactly once.")
        if not data["units"].eq("BCF").all():
            raise ValueError("Storage observations must use BCF units.")
        if data["value"].lt(0).any():
            raise ValueError("Storage values cannot be negative.")
        weeks = pd.to_datetime(data["week_ending_date"])
        expected_weeks = pd.date_range(start=self.config["start_date"], end=weeks.max(), freq="W-FRI")
        if set(weeks) != set(expected_weeks):
            raise ValueError("Storage history must include every Friday from the configured start date.")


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
