"""Table schemas, shared by packages, pipelines and the catalog."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from packline.errors import SchemaError
from packline.tables.types import ColumnType

# Identifiers end up as SQL names, so they are limited to a safe subset.
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,62}$")]


class Column(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Identifier
    type: ColumnType
    nullable: bool = True
    description: str | None = None


class ForeignKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columns: list[Identifier] = Field(min_length=1)
    references: Identifier
    referenced_columns: list[Identifier] = Field(min_length=1)

    @model_validator(mode="after")
    def _same_length(self) -> Self:
        if len(self.columns) != len(self.referenced_columns):
            raise ValueError("columns and referenced_columns must have the same length")
        return self


class TableSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Identifier
    description: str | None = None
    columns: list[Column] = Field(min_length=1)
    primary_key: list[Identifier] = Field(default_factory=list)
    foreign_keys: list[ForeignKey] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _not_reserved(cls, value: str) -> str:
        if value.startswith("sqlite_"):
            raise ValueError("table names starting with 'sqlite_' are reserved")
        return value

    @model_validator(mode="after")
    def _keys_use_known_columns(self) -> Self:
        names = self.column_names
        duplicates = sorted({n for n in names if names.count(n) > 1})
        if duplicates:
            raise ValueError(f"duplicate columns: {', '.join(duplicates)}")
        if len(set(self.primary_key)) != len(self.primary_key):
            raise ValueError("primary_key repeats a column")
        used = [*self.primary_key, *(c for fk in self.foreign_keys for c in fk.columns)]
        unknown = sorted(set(used) - set(names))
        if unknown:
            raise ValueError(f"keys use unknown columns: {', '.join(unknown)}")
        return self

    @property
    def column_names(self) -> list[str]:
        return [column.name for column in self.columns]

    def column(self, name: str) -> Column | None:
        return next((column for column in self.columns if column.name == name), None)


def check_schema_set(tables: Iterable[TableSchema]) -> None:
    """Check that a group of tables forms one consistent schema."""
    tables = list(tables)
    if not tables:
        raise SchemaError("A schema needs at least one table")
    by_name = {table.name: table for table in tables}
    problems: list[str] = []
    if len(by_name) != len(tables):
        problems.append("table names must be unique")

    for table in tables:
        for fk in table.foreign_keys:
            label = f"{table.name}({', '.join(fk.columns)})"
            target = by_name.get(fk.references)
            if target is None:
                problems.append(f"{label} references unknown table {fk.references}")
                continue
            if sorted(fk.referenced_columns) != sorted(target.primary_key):
                problems.append(f"{label} must reference the primary key of {target.name}")
                continue
            for local_name, target_name in zip(fk.columns, fk.referenced_columns, strict=True):
                local, remote = table.column(local_name), target.column(target_name)
                if local.type is not remote.type:
                    problems.append(
                        f"{table.name}.{local_name} is {local.type} but "
                        f"{target.name}.{target_name} is {remote.type}"
                    )
    if problems:
        raise SchemaError("Table schemas are not consistent", problems)
