"""Column types and their text, JSON and storage representations.

In memory, values are plain Python objects: ``str``, ``int``, ``Decimal``,
``bool``, ``date`` and timezone-aware ``datetime``. ``None`` is always null.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

_INTEGER = re.compile(r"[+-]?[0-9]+")
_MIN_INT, _MAX_INT = -(2**63), 2**63 - 1


class ColumnType(StrEnum):
    STRING = "string"
    INTEGER = "integer"
    DECIMAL = "decimal"
    BOOLEAN = "boolean"
    DATE = "date"
    TIMESTAMP = "timestamp"


def parse_text(raw: str, column_type: ColumnType) -> Any:
    """Parse a non-null text value. Raises ``ValueError`` when it does not fit."""
    if column_type is ColumnType.STRING:
        return raw
    text = raw.strip()
    if column_type is ColumnType.INTEGER:
        if not _INTEGER.fullmatch(text):
            raise ValueError(f"{raw!r} is not an integer")
        return _check_int(int(text))
    if column_type is ColumnType.DECIMAL:
        return _parse_decimal(text)
    if column_type is ColumnType.BOOLEAN:
        lowered = text.lower()
        if lowered in ("true", "1"):
            return True
        if lowered in ("false", "0"):
            return False
        raise ValueError(f"{raw!r} is not a boolean")
    if column_type is ColumnType.DATE:
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{raw!r} is not an ISO date") from None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{raw!r} is not an ISO timestamp") from None
    # Timestamps without an offset are taken as UTC.
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def parse_json(raw: Any, column_type: ColumnType) -> Any:
    """Parse a value decoded from JSON. ``None`` stays null."""
    if raw is None:
        return None
    if column_type is ColumnType.STRING:
        if isinstance(raw, str):
            return raw
        raise ValueError(f"{raw!r} is not a string")
    if column_type is ColumnType.BOOLEAN:
        if isinstance(raw, bool):
            return raw
        raise ValueError(f"{raw!r} is not a boolean")
    if isinstance(raw, bool):
        raise ValueError(f"{raw!r} is not a valid {column_type}")
    if column_type is ColumnType.INTEGER and isinstance(raw, int):
        return _check_int(raw)
    if column_type is ColumnType.DECIMAL and isinstance(raw, int | float | Decimal):
        return _parse_decimal(str(raw))
    if isinstance(raw, str):
        return parse_text(raw, column_type)
    raise ValueError(f"{raw!r} is not a valid {column_type}")


def to_text(value: Any) -> str:
    """Format a non-null value so that ``parse_text`` reads it back unchanged."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, date):  # datetime is a subclass of date
        return value.isoformat()
    return str(value)


def to_json(value: Any) -> Any:
    """Format a value for JSON. Decimals become strings to keep their precision."""
    if value is None or isinstance(value, bool | int | str):
        return value
    return to_text(value)


def to_storage(value: Any) -> Any:
    if isinstance(value, bool):
        return int(value)
    if value is None or isinstance(value, int | str):
        return value
    return to_text(value)


def from_storage(value: Any, column_type: ColumnType) -> Any:
    if value is None:
        return None
    if column_type is ColumnType.BOOLEAN:
        return bool(value)
    if column_type in (ColumnType.INTEGER, ColumnType.STRING):
        return value
    if column_type is ColumnType.DECIMAL and not isinstance(value, str):
        return _parse_decimal(str(value))
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
    if isinstance(value, date) and column_type is ColumnType.DATE:
        return value
    return parse_text(str(value), column_type)


def _check_int(value: int) -> int:
    if not _MIN_INT <= value <= _MAX_INT:
        raise ValueError(f"{value} does not fit in a 64-bit integer")
    return value


def _parse_decimal(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"{text!r} is not a decimal") from None
    if not value.is_finite():
        raise ValueError(f"{text!r} is not a finite decimal")
    return value
