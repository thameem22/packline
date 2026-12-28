"""Package archives and export archives on disk, and base view data in PostgreSQL.

Each base view version is one PostgreSQL schema holding all of its tables.
Schemas are named after catalog ids, written once, and never changed afterwards.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import Engine, text

from packline.tables import ColumnType, TableData, TableSchema
from packline.tables.data import Row
from packline.tables.types import from_storage, to_storage

_VERSION_ID = re.compile(r"^[0-9a-f]{32}$")

_SQL_TYPES = {
    ColumnType.STRING: "TEXT",
    ColumnType.INTEGER: "BIGINT",
    ColumnType.DECIMAL: "TEXT",
    ColumnType.BOOLEAN: "BOOLEAN",
    ColumnType.DATE: "DATE",
    ColumnType.TIMESTAMP: "TIMESTAMPTZ",
}


class Storage:
    def __init__(self, root: Path, engine: Engine) -> None:
        self.root = root
        self.engine = engine
        for folder in ("packages", "exports"):
            (root / folder).mkdir(parents=True, exist_ok=True)

    def package_path(self, package_id: str) -> Path:
        return self.root / "packages" / f"{package_id}.zip"

    def export_path(self, export_id: str) -> Path:
        return self.root / "exports" / f"{export_id}.zip"

    def write_file(self, path: Path, content: bytes) -> None:
        temporary = path.with_suffix(".tmp")
        try:
            temporary.write_bytes(content)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def write_view(self, version_id: str, tables: Iterable[TableData]) -> None:
        schema = _view_schema(version_id)
        with self.engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {_quote(schema)}"))
            connection.execute(text(f"SET LOCAL search_path TO {_quote(schema)}"))
            created = list(tables)
            for table in created:
                connection.execute(text(_create_table_sql(table.schema, foreign_keys=False)))
            for table in created:
                for statement in _foreign_key_sql(table.schema):
                    connection.execute(text(statement))
            for table in created:
                if not table.rows:
                    continue
                names = table.schema.column_names
                placeholders = ", ".join(f":{name}" for name in names)
                connection.execute(
                    text(
                        f"INSERT INTO {_quote(table.name)} ({_quote_all(names)}) "
                        f"VALUES ({placeholders})"
                    ),
                    [
                        {name: _bind(row[name], table.schema.column(name).type) for name in names}
                        for row in table.rows
                    ],
                )

    def drop_view(self, version_id: str) -> None:
        schema = _view_schema(version_id)
        with self.engine.begin() as connection:
            connection.execute(text(f"DROP SCHEMA IF EXISTS {_quote(schema)} CASCADE"))

    def read_view_table(
        self,
        version_id: str,
        schema: TableSchema,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Row]:
        order = _quote_all(schema.primary_key) if schema.primary_key else "ctid"
        query = (
            f"SELECT {_quote_all(schema.column_names)} "
            f"FROM {_quote(_view_schema(version_id))}.{_quote(schema.name)} "
            f"ORDER BY {order} LIMIT :limit OFFSET :offset"
        )
        with self.engine.connect() as connection:
            records = connection.execute(
                text(query),
                {"limit": limit, "offset": offset},
            )
            return [
                {
                    column.name: from_storage(value, column.type)
                    for column, value in zip(schema.columns, record, strict=True)
                }
                for record in records
            ]


def _view_schema(version_id: str) -> str:
    if not _VERSION_ID.fullmatch(version_id):
        raise ValueError(f"not a version id: {version_id}")
    return f"v_{version_id}"


def _bind(value, column_type: ColumnType):
    if value is None:
        return None
    if column_type is ColumnType.DECIMAL:
        return to_storage(value)
    return value


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _quote_all(names: Iterable[str]) -> str:
    return ", ".join(_quote(name) for name in names)


def _create_table_sql(schema: TableSchema, *, foreign_keys: bool = True) -> str:
    parts = [
        f"{_quote(c.name)} {_SQL_TYPES[c.type]}{'' if c.nullable else ' NOT NULL'}"
        for c in schema.columns
    ]
    if schema.primary_key:
        parts.append(f"PRIMARY KEY ({_quote_all(schema.primary_key)})")
    if foreign_keys:
        parts.extend(_foreign_key_clauses(schema))
    return f"CREATE TABLE {_quote(schema.name)} ({', '.join(parts)})"


def _foreign_key_sql(schema: TableSchema) -> list[str]:
    return [
        f"ALTER TABLE {_quote(schema.name)} ADD {clause}" for clause in _foreign_key_clauses(schema)
    ]


def _foreign_key_clauses(schema: TableSchema) -> list[str]:
    return [
        (
            f"FOREIGN KEY ({_quote_all(fk.columns)}) REFERENCES "
            f"{_quote(fk.references)} ({_quote_all(fk.referenced_columns)})"
        )
        for fk in schema.foreign_keys
    ]
