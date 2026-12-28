"""Files on disk: package archives, export archives and base view data.

Each base view version is one SQLite file holding all of its tables. Files are
named after catalog ids, written once, and never changed afterwards.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from packline.tables import ColumnType, TableData, TableSchema
from packline.tables.data import Row
from packline.tables.types import from_storage, to_storage

_SQL_TYPES = {
    ColumnType.STRING: "TEXT",
    ColumnType.INTEGER: "INTEGER",
    ColumnType.DECIMAL: "TEXT",
    ColumnType.BOOLEAN: "INTEGER",
    ColumnType.DATE: "TEXT",
    ColumnType.TIMESTAMP: "TEXT",
}


class Storage:
    def __init__(self, root: Path) -> None:
        self.root = root
        for folder in ("packages", "exports", "views"):
            (root / folder).mkdir(parents=True, exist_ok=True)

    def package_path(self, package_id: str) -> Path:
        return self.root / "packages" / f"{package_id}.zip"

    def export_path(self, export_id: str) -> Path:
        return self.root / "exports" / f"{export_id}.zip"

    def view_path(self, version_id: str) -> Path:
        return self.root / "views" / f"{version_id}.db"

    def write_file(self, path: Path, content: bytes) -> None:
        temporary = path.with_suffix(".tmp")
        try:
            temporary.write_bytes(content)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def write_view(self, version_id: str, tables: Iterable[TableData]) -> None:
        path = self.view_path(version_id)
        temporary = path.with_suffix(".tmp")
        try:
            with closing(sqlite3.connect(temporary)) as connection:
                for table in tables:
                    connection.execute(_create_table_sql(table.schema))
                    names = table.schema.column_names
                    placeholders = ", ".join("?" for _ in names)
                    connection.executemany(
                        f"INSERT INTO {_quote(table.name)} ({_quote_all(names)}) "
                        f"VALUES ({placeholders})",
                        ([to_storage(row[name]) for name in names] for row in table.rows),
                    )
                connection.commit()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def read_view_table(
        self,
        version_id: str,
        schema: TableSchema,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Row]:
        order = _quote_all(schema.primary_key) if schema.primary_key else "rowid"
        query = (
            f"SELECT {_quote_all(schema.column_names)} FROM {_quote(schema.name)} "
            f"ORDER BY {order} LIMIT ? OFFSET ?"
        )
        uri = f"{self.view_path(version_id).resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            # SQLite reads a negative limit as "no limit".
            records = connection.execute(query, (-1 if limit is None else limit, offset))
            return [
                {
                    column.name: from_storage(value, column.type)
                    for column, value in zip(schema.columns, record, strict=True)
                }
                for record in records
            ]


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _quote_all(names: Iterable[str]) -> str:
    return ", ".join(_quote(name) for name in names)


def _create_table_sql(schema: TableSchema) -> str:
    parts = [
        f"{_quote(c.name)} {_SQL_TYPES[c.type]}{'' if c.nullable else ' NOT NULL'}"
        for c in schema.columns
    ]
    if schema.primary_key:
        parts.append(f"PRIMARY KEY ({_quote_all(schema.primary_key)})")
    for fk in schema.foreign_keys:
        parts.append(
            f"FOREIGN KEY ({_quote_all(fk.columns)}) REFERENCES "
            f"{_quote(fk.references)} ({_quote_all(fk.referenced_columns)})"
        )
    return f"CREATE TABLE {_quote(schema.name)} ({', '.join(parts)})"
