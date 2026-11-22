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
    table_name = schema["table_name"]
    table = _quote_identifier(table_name)
    columns, keys = schema["columns"], schema["primary_key"]

    expected, definitions = {}, []
    for name, specification in columns.items():
        quoted = _quote_identifier(name)
        kind = _SQLITE_TYPES[specification["type"]]
        nullable = specification.get("nullable", name not in keys)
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
