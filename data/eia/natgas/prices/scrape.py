"""Archive real EIA daily futures prices, separate from dummy backtest logic."""

import argparse
from datetime import date
from pathlib import Path
from typing import ClassVar
from urllib.request import urlopen

import pandas as pd
import yaml

from data.eia.client import _numeric_value, download_series, read_capture
from data.eia.natgas.prices.contracts import FIRST_TRADE_DATE, LAST_TRADE_DATE, dated_contract
from database.schema import initialize_database
from system.etl.scrape import BaseScraper


_COLUMNS = ["trade_date", "contract", "value"]


class EiaPricesScraper(BaseScraper):
    table_name: ClassVar[str] = "eia_natgas_prices"
    raw_file_extension: ClassVar[str] = "json"
    config_path: ClassVar[Path] = Path(__file__).with_name("config.yaml")

    def __init__(self):
        super().__init__()
        self.config = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        if self.config["table_name"] != self.table_name:
            raise ValueError("The price source configuration is invalid.")
        expected = {f"RNGC{number}": number for number in (1, 2, 3, 4)}
        if self.config["series"] != expected:
            raise ValueError("Configure EIA contracts 1 through 4 with their original identities.")
        self.start_date = date.fromisoformat(str(self.config["start_date"]))
        self.end_date = date.fromisoformat(str(self.config["end_date"]))
        if self.start_date > self.end_date:
            raise ValueError("Price start_date must not be after end_date.")
        if self.end_date > LAST_TRADE_DATE:
            raise ValueError("EIA futures prices stop on 2024-04-05; configure end_date on or before that date.")
        if self.start_date < FIRST_TRADE_DATE:
            raise ValueError("The historical contract calendar starts on 2014-04-06.")

    def get_raw(self) -> bytes:
        return download_series(self.config, frequency="daily", open_url=urlopen)

    def process_data(self, raw_data: bytes) -> pd.DataFrame:
        observations = []
        for row in read_capture(raw_data):
            if row["units"] != "$/MMBTU":
                raise ValueError("Prices must use the original EIA $/MMBTU units.")
            trade_date = date.fromisoformat(row["period"])
            observations.append({
                "trade_date": trade_date,
                "contract": dated_contract(trade_date, self.config["series"][row["series"]]),
                "value": _numeric_value(row["value"]),
            })
        data = pd.DataFrame(observations, columns=_COLUMNS).astype({"value": "float64"})
        return data.sort_values(["trade_date", "contract"]).reset_index(drop=True)

    def validate(self, data: pd.DataFrame) -> None:
        if (data.empty or data.duplicated(["trade_date", "contract"]).any()
                or not data.groupby("trade_date")["contract"].nunique().eq(4).all()):
            raise ValueError("Each reported trade date must contain all four price series exactly once.")
        days = pd.to_datetime(data["trade_date"])
        if (days.lt(pd.Timestamp(self.start_date)).any() or days.gt(pd.Timestamp(self.end_date)).any()
                or days.dt.day_of_week.ge(5).any()):
            raise ValueError("Price observations must use weekdays within the configured date bounds.")
        if ((days.min().date() - self.start_date).days > 7
                or (self.end_date - days.max().date()).days > 7):
            raise ValueError("The returned prices do not span the requested history.")


def main(*, force: bool = False) -> None:
    scraper = EiaPricesScraper()
    created = initialize_database(scraper.config_path)
    rows = scraper.run(force=created or force)
    print("Raw data unchanged; skipped processing." if rows is None
          else f"Loaded {rows:,} daily price observations into {scraper.table_name}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Capture published EIA daily natural gas futures prices.")
    parser.add_argument("--force", action="store_true", help="Process the source even when its raw data is unchanged.")
    main(force=parser.parse_args().force)
