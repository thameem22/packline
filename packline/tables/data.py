from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from packline.tables.schema import TableSchema

Row = dict[str, Any]


@dataclass
class TableData:
    """A table schema together with its rows, held in memory."""

    schema: TableSchema
    rows: list[Row] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.schema.name


def count_rows(tables: dict[str, TableData]) -> int:
    return sum(len(table.rows) for table in tables.values())
