"""Download, archive, validate, and persist a source snapshot."""

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import ClassVar

import pandas as pd

from database.database import upsert as upsert_data
from system.config_reader import read_config
from utilities.hash import compute_hash


class BaseScraper(ABC):
    table_name: ClassVar[str] = ""
    raw_file_extension: ClassVar[str] = "json"

    def __init__(self) -> None:
        if not self.table_name:
            raise ValueError("Define table_name on the scraper.")
        self.raw_data_dir: Path = read_config()["RAW_DATA_DIR"]
        self.raw_data_dir.mkdir(parents=True, exist_ok=True)

    @abstractmethod
    def get_raw(self) -> bytes:
        """Download a complete source snapshot as bytes."""
        raise NotImplementedError

    @abstractmethod
    def process_data(self, raw_data: bytes) -> pd.DataFrame:
        """Convert archived source content into the destination's columns."""
        raise NotImplementedError

    @abstractmethod
    def validate(self, data: pd.DataFrame) -> None:
        """Raise an exception when the processed snapshot is invalid."""
        raise NotImplementedError

    def upsert(self, data: pd.DataFrame) -> int:
        return upsert_data(data, table_name=self.table_name)

    def _latest_raw_hash(self) -> str | None:
        pattern = re.compile(
            rf"{re.escape(self.table_name)}_\d{{4}}-\d{{2}}-\d{{2}}\.([0-9a-f]{{64}})"
            rf"\.{re.escape(self.raw_file_extension)}"
        )
        snapshots = [
            path for path in self.raw_data_dir.iterdir()
            if path.is_file() and pattern.fullmatch(path.name)
        ]
        latest = max(snapshots, key=lambda path: path.stat().st_mtime_ns, default=None)
        return pattern.fullmatch(latest.name).group(1) if latest else None

    def run(self, *, force: bool = False) -> int | None:
        """Return processed row count, or None when the download is unchanged.

        Only successfully persisted captures become the next hash baseline.
        Failed processing leaves a pending raw file available for inspection.
        """
        print("Downloading source data...", flush=True)
        raw_data = self.get_raw()
        if not isinstance(raw_data, bytes):
            raise TypeError("get_raw() must return bytes.")
        digest = compute_hash(raw_data)
        if not force and digest == self._latest_raw_hash():
            return None

        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        raw_path = self.raw_data_dir / f"{self.table_name}_{day}.{digest}.{self.raw_file_extension}"
        with NamedTemporaryFile(
            dir=self.raw_data_dir, prefix=f"{raw_path.name}.", suffix=".pending", delete=False,
        ) as file:
            file.write(raw_data)
            pending_path = Path(file.name)

        print("Processing and validating data...", flush=True)
        data = self.process_data(raw_data)
        self.validate(data)
        print(f"Writing {len(data):,} observations to SQLite...", flush=True)
        rows = self.upsert(data)
        pending_path.replace(raw_path)
        return rows
