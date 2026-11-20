"""Read stored observations at the latest or an earlier UTC capture time.

Observation date bounds are inclusive. Capture intervals are half-open:
valid_from <= as_of < valid_to, with a missing valid_to denoting the current row.
Reads never initialize a database or create runtime directories.
"""

from collections.abc import Sequence
from datetime import date, datetime

import pandas as pd

from database.database import read_query


_TABLE = "eia_natgas_storage"
_COLUMNS = "week_ending_date, series, region, storage_type, value, units, valid_from, valid_to"
__all__ = ["get_storage", "list_vintages", "get_vintages"]


def _date_bound(value):
    if value is None:
        return None
    if not isinstance(value, (str, date, pd.Timestamp)):
        raise TypeError("Observation date filters must be dates or date strings.")
    try:
        timestamp = pd.Timestamp(value)
    except (ValueError, TypeError):
        raise ValueError("Observation date filters must contain valid dates.") from None
    if pd.isna(timestamp):
        raise ValueError("Observation date filters cannot be missing.")
    return timestamp.date().isoformat()


def _capture_time(value):
    if value is None:
        return None
    if not isinstance(value, (str, datetime, pd.Timestamp)):
        raise TypeError("as_of must be a timezone-aware timestamp or timestamp string.")
    try:
        timestamp = pd.Timestamp(value)
    except (ValueError, TypeError):
        raise ValueError("as_of must be a valid timezone-aware timestamp.") from None
    if pd.isna(timestamp) or timestamp.tzinfo is None:
        raise ValueError("as_of must include a timezone.")
    return timestamp.tz_convert("UTC").floor("us").isoformat(timespec="microseconds")


def get_storage(
    series: str | Sequence[str] | None = None,
    start_date: str | date | None = None,
    end_date: str | date | None = None,
    as_of: str | datetime | None = None,
) -> pd.DataFrame:
    """Read original observations; series accepts an EIA identifier or a sequence.

    Return date columns as pandas datetimes, validity timestamps as UTC-aware
    datetimes, and values as floats with unavailable source values left missing.
    """
    cutoff = _capture_time(as_of)
    conditions, params = [], []
    if cutoff is None:
        conditions.append("valid_to IS NULL")
    else:
        conditions.append("valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)")
        params.extend([cutoff, cutoff])
    if series is not None:
        if isinstance(series, str):
            selected = [series]
        elif isinstance(series, Sequence):
            selected = list(series)
        else:
            raise TypeError("series must be an EIA identifier or a sequence of identifiers.")
        if any(not isinstance(item, str) for item in selected):
            raise TypeError("series filters must contain strings.")
        if selected:
            conditions.append("series IN (" + ", ".join("?" for _ in selected) + ")")
            params.extend(selected)
        else:
            conditions.append("0")
    start, end = _date_bound(start_date), _date_bound(end_date)
    if start is not None and end is not None and start > end:
        raise ValueError("start_date must not be after end_date.")
    for operator, value in ((">=", start), ("<=", end)):
        if value is not None:
            conditions.append(f"week_ending_date {operator} ?")
            params.append(value)
    data = read_query(
        f"SELECT {_COLUMNS} FROM {_TABLE} WHERE {' AND '.join(conditions)} "
        "ORDER BY week_ending_date, series",
        params, dtype={"value": "float64"},
    )
    data["week_ending_date"] = pd.to_datetime(data["week_ending_date"])
    for column in ("valid_from", "valid_to"):
        data[column] = pd.to_datetime(data[column], utc=True)
    return data


def list_vintages() -> list[pd.Timestamp]:
    """List UTC capture timestamps that first stored a new or changed observation."""
    data = read_query(f"SELECT DISTINCT valid_from FROM {_TABLE} ORDER BY valid_from")
    return pd.to_datetime(data["valid_from"], utc=True).tolist()


def get_vintages() -> list[pd.Timestamp]:
    """Alias for list_vintages()."""
    return list_vintages()
