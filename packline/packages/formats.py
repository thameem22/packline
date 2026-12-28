"""Read and write table rows as CSV or JSON Lines."""

from __future__ import annotations

import csv
import io
import json
from decimal import Decimal
from typing import Any

from packline.errors import ExportError, PackageError
from packline.packages.manifest import FileFormat, PackageTable
from packline.tables import TableData
from packline.tables.data import Row
from packline.tables.types import parse_json, parse_text, to_json, to_text

# Written for nulls in exported CSV files, so that empty strings survive.
EXPORT_NULL = "\\N"


def read_rows(content: bytes, table: PackageTable) -> list[Row]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PackageError(f"{table.file} is not UTF-8") from exc
    if table.format is FileFormat.CSV:
        return _read_csv(text, table)
    return _read_jsonl(text, table)


def write_rows(table: TableData, file_format: FileFormat) -> bytes:
    if file_format is FileFormat.CSV:
        return _write_csv(table)
    return _write_jsonl(table)


def _read_csv(text: str, table: PackageTable) -> list[Row]:
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    rows: list[Row] = []
    try:
        header = next(reader, None)
        if header is None:
            raise PackageError(f"{table.file} has no header row")
        _check_header(header, table)
        columns = [table.column(name) for name in header]
        for values in reader:
            if not values:
                continue
            where = f"{table.file} line {reader.line_num}"
            if len(values) != len(columns):
                raise PackageError(f"{where}: expected {len(columns)} values, got {len(values)}")
            row: Row = {}
            for column, raw in zip(columns, values, strict=True):
                if raw == table.null_value:
                    row[column.name] = None
                    continue
                try:
                    row[column.name] = parse_text(raw, column.type)
                except ValueError as exc:
                    raise PackageError(f"{where}, column {column.name}: {exc}") from exc
            rows.append(row)
    except csv.Error as exc:
        raise PackageError(f"{table.file} line {reader.line_num}: {exc}") from exc
    return rows


def _check_header(header: list[str], table: PackageTable) -> None:
    problems = []
    if len(set(header)) != len(header):
        problems.append("a column appears twice")
    missing = [name for name in table.column_names if name not in header]
    extra = [name for name in header if table.column(name) is None]
    if missing:
        problems.append(f"missing {', '.join(missing)}")
    if extra:
        problems.append(f"unexpected {', '.join(extra)}")
    if problems:
        raise PackageError(f"{table.file} header does not match the manifest", problems)


def _read_jsonl(text: str, table: PackageTable) -> list[Row]:
    rows: list[Row] = []
    # Split on "\n" only: str.splitlines would also break on U+2028 inside strings.
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.strip():
            continue
        where = f"{table.file} line {number}"
        try:
            record = json.loads(line, parse_float=Decimal, parse_constant=_reject_constant)
        except ValueError as exc:
            raise PackageError(f"{where}: {exc}") from exc
        if not isinstance(record, dict):
            raise PackageError(f"{where}: expected a JSON object")
        extra = [name for name in record if table.column(name) is None]
        if extra:
            raise PackageError(f"{where}: unexpected {', '.join(extra)}")
        row: Row = {}
        for column in table.columns:
            try:
                row[column.name] = parse_json(record.get(column.name), column.type)
            except ValueError as exc:
                raise PackageError(f"{where}, column {column.name}: {exc}") from exc
        rows.append(row)
    return rows


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not allowed")


def _write_csv(table: TableData) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    names = table.schema.column_names
    writer.writerow(names)
    for row in table.rows:
        values = []
        for name in names:
            value = row[name]
            if value == EXPORT_NULL:
                raise ExportError(
                    f"{table.name}.{name} contains the text {EXPORT_NULL}, which CSV exports "
                    "use for null. Export as jsonl instead"
                )
            values.append(EXPORT_NULL if value is None else to_text(value))
        writer.writerow(values)
    return buffer.getvalue().encode("utf-8")


def _write_jsonl(table: TableData) -> bytes:
    names = table.schema.column_names
    lines = [
        json.dumps({name: to_json(row[name]) for name in names}, ensure_ascii=False)
        for row in table.rows
    ]
    return "".join(f"{line}\n" for line in lines).encode("utf-8")
