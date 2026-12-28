from __future__ import annotations

from copy import deepcopy
from decimal import Decimal

import pytest
from pydantic import ValidationError

from packline.errors import IntegrityCheckError, SchemaError, StepError
from packline.pipelines import load_steps
from packline.pipelines.steps import apply_step
from packline.tables import TableData, check_integrity
from tests.conftest import make_table


@pytest.fixture
def tables() -> dict[str, TableData]:
    authors = make_table(
        "authors",
        {"id": "integer", "name": "string"},
        [(1, "a"), (2, None), (3, "c")],
        primary_key=["id"],
    )
    books = make_table(
        "books",
        {"isbn": "string", "author_id": "integer", "price": "decimal"},
        [("x", 1, Decimal("5")), ("y", 1, None), ("z", 3, Decimal("9.50"))],
        primary_key=["isbn"],
        foreign_keys=[
            {"columns": ["author_id"], "references": "authors", "referenced_columns": ["id"]}
        ],
    )
    return {"authors": authors, "books": books}


def apply(tables: dict[str, TableData], **step) -> dict[str, TableData]:
    before = deepcopy(tables)
    result = apply_step(load_steps([step])[0], tables)
    assert tables == before, "steps must not modify their input"
    return result


def test_renames_follow_through_to_foreign_keys(tables) -> None:
    result = apply(tables, type="rename_table", table="authors", to="writers")
    result = apply(result, type="rename_columns", table="writers", columns={"id": "writer_id"})
    fk = result["books"].schema.foreign_keys[0]
    assert (fk.references, fk.referenced_columns) == ("writers", ["writer_id"])
    assert result["writers"].schema.primary_key == ["writer_id"]
    check_integrity(result)


def test_columns_can_swap_names(tables) -> None:
    swap = {"isbn": "price", "price": "isbn"}
    result = apply(tables, type="rename_columns", table="books", columns=swap)
    assert result["books"].rows[0] == {"price": "x", "author_id": 1, "isbn": Decimal("5")}


def test_rename_onto_an_existing_column_fails(tables) -> None:
    with pytest.raises(StepError, match="duplicate columns"):
        apply(tables, type="rename_columns", table="books", columns={"isbn": "price"})


def test_referenced_table_cannot_be_dropped(tables) -> None:
    with pytest.raises(StepError, match="referenced by books"):
        apply(tables, type="drop_table", table="authors")
    assert list(apply(tables, type="drop_table", table="books")) == ["authors"]


def test_dropping_a_foreign_key_column_drops_the_key(tables) -> None:
    result = apply(tables, type="drop_columns", table="books", columns=["author_id"])
    assert result["books"].schema.foreign_keys == []
    with pytest.raises(StepError, match="Primary key"):
        apply(tables, type="drop_columns", table="books", columns=["isbn"])


def test_cast_can_fail_or_give_null(tables) -> None:
    step = {"type": "cast_column", "table": "authors", "column": "name", "to": "integer"}
    with pytest.raises(StepError, match="row 1"):
        apply(tables, **step)
    result = apply(tables, **step, on_error="null")
    assert [row["name"] for row in result["authors"].rows] == [None, None, None]


def test_casting_one_side_of_a_foreign_key_is_caught(tables) -> None:
    result = apply(tables, type="cast_column", table="authors", column="id", to="string")
    with pytest.raises(SchemaError, match="books.author_id is integer"):
        check_integrity(result)


def test_fill_nulls_checks_the_type(tables) -> None:
    step = {"type": "fill_nulls", "table": "books", "column": "price"}
    assert apply(tables, **step, value=1.5)["books"].rows[1]["price"] == Decimal("1.5")
    with pytest.raises(StepError, match="not a decimal"):
        apply(tables, **step, value="cheap")


@pytest.mark.parametrize(
    ("op", "value", "kept"),
    [
        ("eq", "5.00", ["x"]),
        ("ne", 5, ["z"]),  # the null price does not match
        ("gte", 5, ["x", "z"]),
        ("lt", 9, ["x"]),
        ("in", [5, "9.5"], ["x", "z"]),
        ("is_null", None, ["y"]),
        ("not_null", None, ["x", "z"]),
    ],
)
def test_filter_rows(tables, op, value, kept) -> None:
    result = apply(tables, type="filter_rows", table="books", column="price", op=op, value=value)
    assert [row["isbn"] for row in result["books"].rows] == kept


def test_filtering_out_a_parent_is_caught(tables) -> None:
    result = apply(tables, type="filter_rows", table="authors", column="id", op="ne", value=3)
    with pytest.raises(IntegrityCheckError, match="1 value.s. missing from authors"):
        check_integrity(result)


def test_deduplicate_keeps_first_or_last(tables) -> None:
    step = {"type": "deduplicate", "table": "books", "keys": ["author_id"]}
    first = apply(tables, **step)["books"].rows
    last = apply(tables, **step, keep="last")["books"].rows
    assert [row["isbn"] for row in first] == ["x", "z"]
    assert [row["isbn"] for row in last] == ["y", "z"]


def test_integrity_reports_nulls_and_duplicate_keys() -> None:
    table = make_table("t", {"id": "integer"}, [(1,), (1,), (None,)], primary_key=["id"])
    with pytest.raises(IntegrityCheckError) as error:
        check_integrity({"t": table})
    assert error.value.details == [
        "t.id has 1 null value(s)",
        "t has 1 duplicate primary key value(s)",
    ]


@pytest.mark.parametrize(
    "step",
    [
        {"type": "explode", "table": "t"},
        {"type": "drop_table", "table": "t", "extra": 1},
        {"type": "drop_table", "table": "Bad Name"},
        {"type": "filter_rows", "table": "t", "column": "c", "op": "eq"},
        {"type": "filter_rows", "table": "t", "column": "c", "op": "in", "value": []},
        {"type": "filter_rows", "table": "t", "column": "c", "op": "is_null", "value": 1},
    ],
)
def test_malformed_steps_are_rejected(step) -> None:
    with pytest.raises(ValidationError):
        load_steps([step])


def test_unknown_table_and_column(tables) -> None:
    with pytest.raises(StepError, match="Table nope does not exist"):
        apply(tables, type="drop_table", table="nope")
    with pytest.raises(StepError, match="books has no column nope"):
        apply(tables, type="drop_columns", table="books", columns=["nope"])
