"""Read-only queries and atomic writes to the configured SQLite database."""

from contextlib import closing
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sqlite3

import pandas as pd

from system.config_reader import read_config
from utilities.hash import compute_hash


def get_change_token() -> str:
    """Detect physical database changes, including writes to a SQLite WAL file."""
    db_path = Path(read_config()["DB_PATH"])
    db_path.stat()  # A read must never create an absent database.
    files = []
    for path in (db_path, db_path.with_name(db_path.name + "-wal")):
        try:
            info = path.stat()
        except FileNotFoundError:
            files.append(None)
        else:
            files.append([info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns])
    return compute_hash(json.dumps([str(db_path), files], separators=(",", ":")))


def _quote_identifier(name: str) -> str:
    if not isinstance(name, str) or not name.strip() or "\x00" in name:
        raise ValueError("SQL identifiers must be nonempty strings without null characters.")
    return '"' + name.replace('"', '""') + '"'


def _connect(*, read_only: bool = False) -> sqlite3.Connection:
    path = Path(read_config()["DB_PATH"])
    mode = "ro" if read_only else "rw"
    return sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=30)


def read_query(sql: str, params=(), *, dtype=None) -> pd.DataFrame:
    """Return query results without permitting writes or creating a database."""
    with closing(_connect(read_only=True)) as connection:
        return pd.read_sql_query(sql, connection, params=params, dtype=dtype)


def _table_metadata(connection: sqlite3.Connection, table_name: str):
    columns = connection.execute(f"PRAGMA table_info({_quote_identifier(table_name)})").fetchall()
    if not columns:
        raise ValueError(f"Table {table_name!r} does not exist; initialize its schema first.")
    keys = tuple(row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5])
    if not keys:
        raise ValueError(f"Table {table_name!r} must have a primary key.")
    return columns, keys


def _sqlite_value(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    if pd.isna(value):
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _write_temporal(connection, data, table_name, columns, keys):
    if "valid_from" not in keys or "valid_to" in keys or len(keys) < 2:
        raise ValueError("Temporal primary keys must include business keys and valid_from only.")
    table = _quote_identifier(table_name)
    fields = [row for row in columns if row[1] not in {"valid_from", "valid_to"}]
    names = [row[1] for row in fields]
    business_keys = [name for name in keys if name != "valid_from"]
    non_keys = [name for name in names if name not in business_keys]
    quoted_names = ", ".join(_quote_identifier(name) for name in names)
    definitions = [
        f"{_quote_identifier(row[1])} {row[2]}{' NOT NULL' if row[3] else ''}"
        for row in fields
    ]
    definitions.append(f"PRIMARY KEY ({', '.join(_quote_identifier(name) for name in business_keys)})")
    connection.execute(f"CREATE TEMP TABLE _incoming ({', '.join(definitions)}) STRICT")
    values = (
        tuple(_sqlite_value(value) for value in row)
        for row in data[names].itertuples(index=False, name=None)
    )
    placeholders = ", ".join("?" for _ in names)
    connection.executemany(f"INSERT INTO _incoming ({quoted_names}) VALUES ({placeholders})", values)

    join = " AND ".join(
        f"current.{_quote_identifier(name)} = incoming.{_quote_identifier(name)}"
        for name in business_keys
    )
    same = " AND ".join(
        f"current.{_quote_identifier(name)} IS incoming.{_quote_identifier(name)}"
        for name in non_keys
    ) or "1"
    connection.execute(
        f"CREATE TEMP TABLE _changes AS SELECT incoming.* FROM _incoming AS incoming "
        f"LEFT JOIN {table} AS current ON {join} AND current.valid_to IS NULL "
        f"WHERE current.valid_from IS NULL OR NOT ({same})"
    )

    # One timestamp closes old intervals and opens their replacements. Capture
    # after taking the write lock so concurrent writers cannot reorder versions.
    captured_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    invalid_clock = connection.execute(
        f"SELECT 1 FROM {table} AS current JOIN _changes AS incoming ON {join} "
        "WHERE current.valid_to IS NULL AND current.valid_from >= ? LIMIT 1",
        (captured_at,),
    ).fetchone()
    if invalid_clock:
        raise ValueError("Capture time must be later than the version being replaced.")
    connection.execute(
        f"UPDATE {table} AS current SET valid_to = ? WHERE current.valid_to IS NULL "
        f"AND EXISTS (SELECT 1 FROM _changes AS incoming WHERE {join})",
        (captured_at,),
    )
    connection.execute(
        f"INSERT INTO {table} ({quoted_names}, valid_from, valid_to) "
        f"SELECT {quoted_names}, ?, NULL FROM _changes",
        (captured_at,),
    )


def upsert(data: pd.DataFrame, *, table_name: str) -> int:
    """Write an existing table atomically and return the number of input rows.

    Temporal tables retain changed versions, with UTC validity timestamps supplied
    here. Missing observations in a later batch do not close existing versions.
    Duplicate business keys in a temporal batch fail the entire transaction.
    """
    if not isinstance(data, pd.DataFrame):
        raise TypeError("data must be a pandas DataFrame.")
    with closing(_connect()) as connection:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            columns, keys = _table_metadata(connection, table_name)
            names = [row[1] for row in columns]
            validity = {"valid_from", "valid_to"} & set(names)
            if validity and len(validity) != 2:
                raise ValueError("Temporal tables require both valid_from and valid_to.")
            expected = set(names) - validity
            if not data.columns.is_unique or set(data.columns) != expected:
                raise ValueError("DataFrame columns must match the destination table exactly.")
            if validity:
                _write_temporal(connection, data, table_name, columns, keys)
            else:
                quoted_names = ", ".join(_quote_identifier(name) for name in names)
                quoted_keys = ", ".join(_quote_identifier(name) for name in keys)
                updates = ", ".join(
                    f"{_quote_identifier(name)} = excluded.{_quote_identifier(name)}"
                    for name in names if name not in keys
                )
                action = f"DO UPDATE SET {updates}" if updates else "DO NOTHING"
                values = (
                    tuple(_sqlite_value(value) for value in row)
                    for row in data[names].itertuples(index=False, name=None)
                )
                placeholders = ", ".join("?" for _ in names)
                connection.executemany(
                    f"INSERT INTO {_quote_identifier(table_name)} ({quoted_names}) "
                    f"VALUES ({placeholders}) ON CONFLICT ({quoted_keys}) {action}", values,
                )
    return len(data)
