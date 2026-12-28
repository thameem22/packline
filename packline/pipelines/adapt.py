"""Fit the tables of a package to the schema published for the dataset."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, time
from decimal import Decimal
from typing import Any

from packline.errors import SchemaMismatchError
from packline.tables import Column, ColumnType, TableData, TableSchema
from packline.tables.types import to_text

Tables = dict[str, TableData]
Convert = Callable[[Any], Any]


def adapt_tables(tables: Tables, published: Iterable[TableSchema]) -> tuple[Tables, list[str]]:
    """Return the tables in their published form, with a note for each change.

    Missing optional columns are added as null and types are converted where no
    value can be lost. Every other difference is reported in one error. Keys and
    nullability come from the published schema; the rows are checked afterwards.
    """
    published = list(published)
    problems: list[str] = []
    notes: list[str] = []
    adapted: Tables = {}

    for schema in published:
        table = tables.get(schema.name)
        if table is None:
            problems.append(f"table {schema.name} is missing")
            continue
        adapted[schema.name] = _adapt_table(table, schema, problems, notes)

    names = {schema.name for schema in published}
    problems += [f"table {name} is not in the schema" for name in tables if name not in names]
    if problems:
        raise SchemaMismatchError("Tables do not fit the published schema", problems)
    return adapted, notes


def _adapt_table(
    table: TableData, schema: TableSchema, problems: list[str], notes: list[str]
) -> TableData:
    converters: dict[str, Convert | None] = {}
    for column in schema.columns:
        label = f"{schema.name}.{column.name}"
        source = table.schema.column(column.name)
        if source is None:
            if not column.nullable or column.name in schema.primary_key:
                problems.append(f"{label} is required but missing")
            else:
                notes.append(f"{label} was missing and is null")
        elif source.type is not column.type:
            convert = _safe_conversion(source, column)
            if convert is None:
                problems.append(f"{label} is {source.type}, expected {column.type}")
            else:
                converters[column.name] = convert
                notes.append(f"{label} was converted from {source.type} to {column.type}")
    problems += [
        f"{schema.name}.{name} is not in the schema"
        for name in table.schema.column_names
        if schema.column(name) is None
    ]

    def adapt_value(name: str, value: Any) -> Any:
        convert = converters.get(name)
        return value if value is None or convert is None else convert(value)

    rows = [
        {name: adapt_value(name, row.get(name)) for name in schema.column_names}
        for row in table.rows
    ]
    return TableData(schema, rows)


def _safe_conversion(source: Column, target: Column) -> Convert | None:
    """A conversion that works for every value of the source type, if there is one."""
    if target.type is ColumnType.STRING:
        return to_text
    if (source.type, target.type) == (ColumnType.INTEGER, ColumnType.DECIMAL):
        return Decimal
    if (source.type, target.type) == (ColumnType.DATE, ColumnType.TIMESTAMP):
        return lambda value: datetime.combine(value, time.min, UTC)
    return None
