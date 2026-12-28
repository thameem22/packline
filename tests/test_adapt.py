from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from packline.errors import SchemaMismatchError
from packline.pipelines.adapt import adapt_tables
from packline.tables import TableSchema
from tests.conftest import make_table

PUBLISHED = TableSchema(
    name="items",
    columns=[
        {"name": "id", "type": "integer", "nullable": False},
        {"name": "price", "type": "decimal"},
        {"name": "added_at", "type": "timestamp"},
        {"name": "label", "type": "string"},
    ],
    primary_key=["id"],
)


def test_matching_tables_need_no_changes() -> None:
    columns = {"id": "integer", "price": "decimal", "added_at": "timestamp", "label": "string"}
    table = make_table("items", columns, [(1, Decimal("2.50"), None, "a")])
    adapted, notes = adapt_tables({"items": table}, [PUBLISHED])
    assert notes == []
    assert adapted["items"].rows == table.rows
    assert adapted["items"].schema == PUBLISHED  # keys come from the published schema


def test_optional_columns_and_safe_types_are_adapted() -> None:
    columns = {"added_at": "date", "id": "integer", "price": "integer"}
    table = make_table("items", columns, [(date(2026, 1, 2), 1, 5), (None, 2, None)])
    adapted, notes = adapt_tables({"items": table}, [PUBLISHED])

    first, second = adapted["items"].rows
    assert first == {
        "id": 1,
        "price": Decimal(5),
        "added_at": datetime(2026, 1, 2, tzinfo=UTC),
        "label": None,
    }
    assert isinstance(first["price"], Decimal)
    assert list(first) == PUBLISHED.column_names
    assert second == {"id": 2, "price": None, "added_at": None, "label": None}
    assert notes == [
        "items.price was converted from integer to decimal",
        "items.added_at was converted from date to timestamp",
        "items.label was missing and is null",
    ]


@pytest.mark.parametrize(
    ("column_type", "value", "text"),
    [("boolean", True, "true"), ("decimal", Decimal("0.10"), "0.10"), ("integer", 7, "7")],
)
def test_anything_can_become_text(column_type, value, text) -> None:
    table = make_table("items", {"id": "integer", "label": column_type}, [(1, value)])
    adapted, _ = adapt_tables({"items": table}, [PUBLISHED])
    assert adapted["items"].rows[0]["label"] == text


def test_all_other_differences_are_reported_together() -> None:
    other = PUBLISHED.model_copy(update={"name": "other"})
    items = make_table("items", {"price": "string", "colour": "string"}, [])
    extra = make_table("extra", {"a": "string"}, [])
    with pytest.raises(SchemaMismatchError) as error:
        adapt_tables({"items": items, "extra": extra}, [PUBLISHED, other])
    assert error.value.details == [
        "items.id is required but missing",
        "items.price is string, expected decimal",
        "items.colour is not in the schema",
        "table other is missing",
        "table extra is not in the schema",
    ]
