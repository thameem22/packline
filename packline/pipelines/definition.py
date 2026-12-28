"""Pipeline step definitions, as stored in the catalog and sent over the API."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from packline.tables.schema import Identifier
from packline.tables.types import ColumnType


class FilterOp(StrEnum):
    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    IN = "in"
    IS_NULL = "is_null"
    NOT_NULL = "not_null"


class _Step(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table: Identifier


class RenameTable(_Step):
    type: Literal["rename_table"] = "rename_table"
    to: Identifier


class DropTable(_Step):
    type: Literal["drop_table"] = "drop_table"


class RenameColumns(_Step):
    type: Literal["rename_columns"] = "rename_columns"
    columns: dict[Identifier, Identifier] = Field(min_length=1)


class DropColumns(_Step):
    type: Literal["drop_columns"] = "drop_columns"
    columns: list[Identifier] = Field(min_length=1)


class CastColumn(_Step):
    type: Literal["cast_column"] = "cast_column"
    column: Identifier
    to: ColumnType
    on_error: Literal["fail", "null"] = "fail"


class FillNulls(_Step):
    type: Literal["fill_nulls"] = "fill_nulls"
    column: Identifier
    value: Any

    @model_validator(mode="after")
    def _value_is_set(self) -> Self:
        if self.value is None:
            raise ValueError("value must not be null")
        return self


class FilterRows(_Step):
    """Keep the rows that match. As in SQL, comparisons never match a null."""

    type: Literal["filter_rows"] = "filter_rows"
    column: Identifier
    op: FilterOp
    value: Any = None

    @model_validator(mode="after")
    def _value_fits_op(self) -> Self:
        if self.op in (FilterOp.IS_NULL, FilterOp.NOT_NULL):
            if self.value is not None:
                raise ValueError(f"{self.op} does not take a value")
        elif self.op is FilterOp.IN:
            if not isinstance(self.value, list) or not self.value or None in self.value:
                raise ValueError("in needs a non-empty list without nulls")
        elif self.value is None:
            raise ValueError(f"{self.op} needs a value")
        return self


class Deduplicate(_Step):
    """Keep one row per key. Uses the primary key, or whole rows, by default."""

    type: Literal["deduplicate"] = "deduplicate"
    keys: list[Identifier] = Field(default_factory=list)
    keep: Literal["first", "last"] = "first"


Step = Annotated[
    RenameTable
    | DropTable
    | RenameColumns
    | DropColumns
    | CastColumn
    | FillNulls
    | FilterRows
    | Deduplicate,
    Field(discriminator="type"),
]

_steps_adapter: TypeAdapter[list[Step]] = TypeAdapter(list[Step])


def load_steps(raw: list[dict[str, Any]]) -> list[Step]:
    return _steps_adapter.validate_python(raw)
