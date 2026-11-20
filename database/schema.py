"""Create or verify STRICT SQLite tables declared in provider YAML files."""

from contextlib import closing
from pathlib import Path
import sqlite3

import yaml

from database.database import _quote_identifier, _table_metadata
from system.config_reader import read_config


_SQLITE_TYPES = {
    "integer": "INTEGER", "float": "REAL", "string": "TEXT",
    "date": "TEXT", "datetime": "TEXT", "boolean": "INTEGER", "blob": "BLOB",
}


def initialize_database(schema_path: str | Path) -> bool:
    """Create or verify a provider table; return whether the table was created."""
    with Path(schema_path).open(encoding="utf-8") as stream:
        schema = yaml.safe_load(stream)
    if not isinstance(schema, dict):
        raise ValueError("The schema must be a YAML mapping.")
    table_name = schema.get("table_name")
    table = _quote_identifier(table_name)
    columns, keys = schema.get("columns"), schema.get("primary_key")
    if not isinstance(columns, dict) or not columns:
        raise ValueError("The schema must define columns.")
    if not isinstance(keys, list) or not keys or any(not isinstance(key, str) for key in keys):
        raise ValueError("primary_key must be a nonempty list of column names.")
    if len(set(keys)) != len(keys) or not set(keys).issubset(columns):
        raise ValueError("Primary-key columns must be distinct and declared in columns.")

    expected, definitions = {}, []
    for name, specification in columns.items():
        quoted = _quote_identifier(name)
        if not isinstance(specification, dict) or specification.get("type") not in _SQLITE_TYPES:
            raise ValueError(f"Unsupported type for column {name!r}.")
        kind = _SQLITE_TYPES[specification["type"]]
        nullable = specification.get("nullable", name not in keys)
        if not isinstance(nullable, bool) or (name in keys and nullable):
            raise ValueError(f"Invalid nullability for column {name!r}.")
        expected[name] = (kind, not nullable)
        definitions.append(f"{quoted} {kind}{'' if nullable else ' NOT NULL'}")
    definitions.append(f"PRIMARY KEY ({', '.join(_quote_identifier(key) for key in keys)})")

    validity = {"valid_from", "valid_to"} & set(columns)
    if validity:
        if len(validity) != 2 or "valid_from" not in keys or "valid_to" in keys or len(keys) < 2:
            raise ValueError("Temporal schemas need both validity columns and business keys plus valid_from.")
        if (columns["valid_from"]["type"] != "datetime"
                or columns["valid_to"]["type"] != "datetime"
                or expected["valid_from"] != ("TEXT", True)
                or expected["valid_to"] != ("TEXT", False)):
            raise ValueError("Validity columns must be datetimes; only valid_to may be nullable.")
        definitions.append("CHECK (valid_to IS NULL OR valid_to > valid_from)")

    path = Path(read_config()["DB_PATH"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=30)) as connection:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            created = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,),
            ).fetchone() is None
            connection.execute(f"CREATE TABLE IF NOT EXISTS {table} ({', '.join(definitions)}) STRICT")
            actual_columns, actual_keys = _table_metadata(connection, table_name)
            actual = {row[1]: (row[2].upper(), bool(row[3])) for row in actual_columns}
            strict = next(
                row[5] for row in connection.execute("PRAGMA table_list")
                if row[0] == "main" and row[1] == table_name
            )
            if actual != expected or tuple(keys) != actual_keys or not strict:
                raise ValueError(f"Existing table {table_name!r} differs from its declared STRICT schema.")
            if validity:
                business_keys = ", ".join(_quote_identifier(key) for key in keys if key != "valid_from")
                index = _quote_identifier(f"{table_name}__current")
                connection.execute(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS {index} ON {table} ({business_keys}) "
                    "WHERE valid_to IS NULL"
                )
                capture_index = _quote_identifier(f"{table_name}__valid_from")
                connection.execute(f"CREATE INDEX IF NOT EXISTS {capture_index} ON {table} (valid_from)")
    return created
