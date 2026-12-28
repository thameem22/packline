"""Step implementations.

A step takes every table in the package and returns the new set of tables. Input
tables are never modified. Whether the result still forms a valid schema is
checked once, after the last step.
"""

from __future__ import annotations

import operator
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from packline.errors import StepError
from packline.pipelines.definition import (
    CastColumn,
    Deduplicate,
    DropColumns,
    DropTable,
    FillNulls,
    FilterOp,
    FilterRows,
    RenameColumns,
    RenameTable,
    Step,
)
from packline.tables import Column, TableData, TableSchema
from packline.tables.types import parse_json, parse_text, to_text

Tables = dict[str, TableData]

_COMPARE = {
    FilterOp.EQ: operator.eq,
    FilterOp.NE: operator.ne,
    FilterOp.GT: operator.gt,
    FilterOp.GTE: operator.ge,
    FilterOp.LT: operator.lt,
    FilterOp.LTE: operator.le,
}


def apply_step(step: Step, tables: Tables) -> Tables:
    if step.table not in tables:
        raise StepError(f"Table {step.table} does not exist")
    return _HANDLERS[type(step)](step, tables)


def _rename_table(step: RenameTable, tables: Tables) -> Tables:
    if step.to in tables:
        raise StepError(f"Table {step.to} already exists")

    def new_name(name: str) -> str:
        return step.to if name == step.table else name

    renamed: Tables = {}
    for table in tables.values():
        foreign_keys = [
            {**fk.model_dump(), "references": new_name(fk.references)}
            for fk in table.schema.foreign_keys
        ]
        name = new_name(table.name)
        renamed[name] = TableData(
            _change(table.schema, name=name, foreign_keys=foreign_keys), table.rows
        )
    return renamed


def _drop_table(step: DropTable, tables: Tables) -> Tables:
    users = [
        table.name
        for table in tables.values()
        if table.name != step.table
        and any(fk.references == step.table for fk in table.schema.foreign_keys)
    ]
    if users:
        raise StepError(f"Table {step.table} is referenced by {', '.join(users)}")
    return {name: table for name, table in tables.items() if name != step.table}


def _rename_columns(step: RenameColumns, tables: Tables) -> Tables:
    source = tables[step.table]
    for name in step.columns:
        _column(source, name)

    def new_name(name: str) -> str:
        return step.columns.get(name, name)

    result: Tables = {}
    for table in tables.values():
        is_source = table.name == step.table
        foreign_keys = []
        for fk in table.schema.foreign_keys:
            changed = fk.model_dump()
            if is_source:
                changed["columns"] = [new_name(name) for name in fk.columns]
            if fk.references == step.table:
                changed["referenced_columns"] = [new_name(name) for name in fk.referenced_columns]
            foreign_keys.append(changed)
        if not is_source:
            result[table.name] = TableData(
                _change(table.schema, foreign_keys=foreign_keys), table.rows
            )
            continue
        schema = _change(
            table.schema,
            columns=[{**c.model_dump(), "name": new_name(c.name)} for c in table.schema.columns],
            primary_key=[new_name(name) for name in table.schema.primary_key],
            foreign_keys=foreign_keys,
        )
        rows = [{new_name(name): value for name, value in row.items()} for row in table.rows]
        result[table.name] = TableData(schema, rows)
    return result


def _drop_columns(step: DropColumns, tables: Tables) -> Tables:
    table = tables[step.table]
    dropped = set(step.columns)
    for name in step.columns:
        _column(table, name)
    in_key = [name for name in table.schema.primary_key if name in dropped]
    if in_key:
        raise StepError(f"Primary key columns cannot be dropped: {', '.join(in_key)}")
    schema = _change(
        table.schema,
        columns=[c.model_dump() for c in table.schema.columns if c.name not in dropped],
        # A foreign key goes away together with any of its columns.
        foreign_keys=[
            fk.model_dump() for fk in table.schema.foreign_keys if not dropped & set(fk.columns)
        ],
    )
    rows = [{k: v for k, v in row.items() if k not in dropped} for row in table.rows]
    return {**tables, table.name: TableData(schema, rows)}


def _cast_column(step: CastColumn, tables: Tables) -> Tables:
    table = tables[step.table]
    _column(table, step.column)
    rows = []
    for number, row in enumerate(table.rows, start=1):
        value = row[step.column]
        if value is not None:
            try:
                value = parse_text(to_text(value), step.to)
            except ValueError as exc:
                if step.on_error == "fail":
                    raise StepError(f"{table.name}.{step.column}, row {number}: {exc}") from exc
                value = None
        rows.append({**row, step.column: value})
    columns = [
        {**c.model_dump(), "type": step.to} if c.name == step.column else c.model_dump()
        for c in table.schema.columns
    ]
    return {**tables, table.name: TableData(_change(table.schema, columns=columns), rows)}


def _fill_nulls(step: FillNulls, tables: Tables) -> Tables:
    table = tables[step.table]
    value = _parse_value(step.value, table, _column(table, step.column))
    rows = [{**row, step.column: value} if row[step.column] is None else row for row in table.rows]
    return {**tables, table.name: TableData(table.schema, rows)}


def _filter_rows(step: FilterRows, tables: Tables) -> Tables:
    table = tables[step.table]
    column = _column(table, step.column)
    matches: Callable[[Any], bool]
    if step.op is FilterOp.IS_NULL:
        matches = lambda value: value is None  # noqa: E731
    elif step.op is FilterOp.NOT_NULL:
        matches = lambda value: value is not None  # noqa: E731
    elif step.op is FilterOp.IN:
        allowed = {_parse_value(item, table, column) for item in step.value}
        matches = lambda value: value is not None and value in allowed  # noqa: E731
    else:
        expected = _parse_value(step.value, table, column)
        compare = _COMPARE[step.op]
        matches = lambda value: value is not None and compare(value, expected)  # noqa: E731
    rows = [row for row in table.rows if matches(row[step.column])]
    return {**tables, table.name: TableData(table.schema, rows)}


def _deduplicate(step: Deduplicate, tables: Tables) -> Tables:
    table = tables[step.table]
    for name in step.keys:
        _column(table, name)
    keys = step.keys or table.schema.primary_key or table.schema.column_names
    kept: dict[tuple, dict[str, Any]] = {}
    for row in table.rows:
        key = tuple(row[name] for name in keys)
        if step.keep == "last":
            kept.pop(key, None)  # so the kept row also takes the later position
            kept[key] = row
        else:
            kept.setdefault(key, row)
    return {**tables, table.name: TableData(table.schema, list(kept.values()))}


_HANDLERS: dict[type, Callable[[Any, Tables], Tables]] = {
    RenameTable: _rename_table,
    DropTable: _drop_table,
    RenameColumns: _rename_columns,
    DropColumns: _drop_columns,
    CastColumn: _cast_column,
    FillNulls: _fill_nulls,
    FilterRows: _filter_rows,
    Deduplicate: _deduplicate,
}


def _column(table: TableData, name: str) -> Column:
    column = table.schema.column(name)
    if column is None:
        raise StepError(f"Table {table.name} has no column {name}")
    return column


def _parse_value(raw: Any, table: TableData, column: Column) -> Any:
    try:
        return parse_json(raw, column.type)
    except ValueError as exc:
        raise StepError(f"Value for {table.name}.{column.name}: {exc}") from exc


def _change(schema: TableSchema, **changes: Any) -> TableSchema:
    """Copy a schema with changes, running its validation again."""
    try:
        return TableSchema(**{**schema.model_dump(), **changes})
    except ValidationError as exc:
        details = [error["msg"] for error in exc.errors()]
        raise StepError(f"Table {schema.name} would become invalid", details) from exc
