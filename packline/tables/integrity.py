"""Row-level checks: nulls, primary keys and foreign keys."""

from __future__ import annotations

from packline.errors import IntegrityCheckError
from packline.tables.data import TableData
from packline.tables.schema import check_schema_set

MAX_REPORTED = 20


def check_integrity(tables: dict[str, TableData]) -> None:
    """Raise ``IntegrityCheckError`` unless every row satisfies its schema."""
    check_schema_set(table.schema for table in tables.values())
    problems: list[str] = []
    for table in tables.values():
        problems += _check_nulls(table)
        problems += _check_primary_key(table)
        problems += _check_foreign_keys(table, tables)
    if problems:
        shown = problems[:MAX_REPORTED]
        if len(problems) > MAX_REPORTED:
            shown.append(f"and {len(problems) - MAX_REPORTED} more")
        raise IntegrityCheckError("Data does not match the schema", shown)


def _check_nulls(table: TableData) -> list[str]:
    schema = table.schema
    # Primary key columns are required even when they are not marked as such.
    required = [c.name for c in schema.columns if not c.nullable or c.name in schema.primary_key]
    problems = []
    for name in required:
        nulls = sum(1 for row in table.rows if row[name] is None)
        if nulls:
            problems.append(f"{table.name}.{name} has {nulls} null value(s)")
    return problems


def _check_primary_key(table: TableData) -> list[str]:
    key = table.schema.primary_key
    if not key:
        return []
    seen: set[tuple] = set()
    duplicates = 0
    for row in table.rows:
        value = tuple(row[name] for name in key)
        if value in seen:
            duplicates += 1
        seen.add(value)
    if not duplicates:
        return []
    return [f"{table.name} has {duplicates} duplicate primary key value(s)"]


def _check_foreign_keys(table: TableData, tables: dict[str, TableData]) -> list[str]:
    problems = []
    for fk in table.schema.foreign_keys:
        parents = {
            tuple(row[name] for name in fk.referenced_columns) for row in tables[fk.references].rows
        }
        orphans = 0
        for row in table.rows:
            value = tuple(row[name] for name in fk.columns)
            # As in SQL, a key with any null part does not reference anything.
            if None not in value and value not in parents:
                orphans += 1
        if orphans:
            problems.append(
                f"{table.name}({', '.join(fk.columns)}) has {orphans} value(s) "
                f"missing from {fk.references}"
            )
    return problems
