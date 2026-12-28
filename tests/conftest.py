from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from packline.config import Settings
from packline.db import Base
from packline.main import create_app
from packline.packages import build_package
from packline.tables import TableData, TableSchema

SCHEMA = {
    "tables": [
        {
            "name": "stations",
            "columns": [
                {"name": "station_id", "type": "integer", "nullable": False},
                {"name": "zone", "type": "string"},
            ],
            "primary_key": ["station_id"],
        },
        {
            "name": "sensors",
            "columns": [
                {"name": "sensor_id", "type": "string", "nullable": False},
                {"name": "kind", "type": "string", "nullable": False},
                {"name": "scale", "type": "decimal", "nullable": False},
                {"name": "active", "type": "boolean", "nullable": False},
            ],
            "primary_key": ["sensor_id"],
        },
        {
            "name": "readings",
            "columns": [
                {"name": "reading_id", "type": "integer", "nullable": False},
                {"name": "station_id", "type": "integer", "nullable": False},
                {"name": "taken_at", "type": "timestamp", "nullable": False},
                {"name": "status", "type": "string"},
                {"name": "site", "type": "string"},
            ],
            "primary_key": ["reading_id"],
            "foreign_keys": [
                {
                    "columns": ["station_id"],
                    "references": "stations",
                    "referenced_columns": ["station_id"],
                }
            ],
        },
        {
            "name": "reading_lines",
            "columns": [
                {"name": "reading_id", "type": "integer", "nullable": False},
                {"name": "line_no", "type": "integer", "nullable": False},
                {"name": "sensor_id", "type": "string", "nullable": False},
                {"name": "quantity", "type": "integer"},
            ],
            "primary_key": ["reading_id", "line_no"],
            "foreign_keys": [
                {
                    "columns": ["reading_id"],
                    "references": "readings",
                    "referenced_columns": ["reading_id"],
                },
                {
                    "columns": ["sensor_id"],
                    "references": "sensors",
                    "referenced_columns": ["sensor_id"],
                },
            ],
        },
    ]
}

PIPELINE = {
    "name": "load_network",
    "target_view": "network_base",
    "steps": [
        {"type": "deduplicate", "table": "stations"},
        {"type": "rename_columns", "table": "stations", "columns": {"stn_id": "station_id"}},
        {"type": "rename_columns", "table": "readings", "columns": {"stn_id": "station_id"}},
        {"type": "fill_nulls", "table": "readings", "column": "status", "value": "ok"},
        {"type": "cast_column", "table": "reading_lines", "column": "quantity", "to": "integer"},
        {"type": "drop_columns", "table": "reading_lines", "columns": ["import_note"]},
    ],
}


def database_url() -> str:
    url = os.environ.get("PACKLINE_DATABASE_URL")
    if not url:
        pytest.exit("Set PACKLINE_DATABASE_URL to a PostgreSQL database before running tests")
    return url


@pytest.fixture
def settings(tmp_path: Path) -> Iterator[Settings]:
    url = database_url()
    engine = create_engine(url)
    with engine.begin() as connection:
        schemas = connection.execute(
            text("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'v\\_%' ESCAPE '\\'")
        )
        for (name,) in schemas:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    Base.metadata.drop_all(engine)
    engine.dispose()
    yield Settings(data_dir=tmp_path / "data", database_url=url, _env_file=None)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def network(client: TestClient) -> TestClient:
    """A client with a dataset, schema, package and pipeline already in place."""
    created = client.post("/datasets", json={"name": "network", "title": "Network", "owner": "ops"})
    assert created.status_code == 201, created.text
    published = client.post("/datasets/network/schema", json=SCHEMA)
    assert published.status_code == 201, published.text
    uploaded = upload(client, messy_package())
    assert uploaded.status_code == 201, uploaded.text
    defined = client.post("/datasets/network/pipelines", json=PIPELINE)
    assert defined.status_code == 201, defined.text
    return client


def upload(client: TestClient, content: bytes, dataset: str = "network"):
    return client.post(f"/datasets/{dataset}/packages", files={"file": ("package.zip", content)})


def run(client: TestClient, version: str = "2026.01", pipeline: str = "load_network") -> dict:
    response = client.post(
        f"/datasets/network/pipelines/{pipeline}/runs", json={"package_version": version}
    )
    assert response.status_code == 201, response.text
    return response.json()


def messy_package() -> bytes:
    """Rows that need the pipeline before they match the published schema."""
    return build_package(
        dataset="network",
        version="2026.01",
        tables=[
            make_table(
                "stations",
                {"stn_id": "integer", "zone": "string"},
                [(1, "north"), (2, "south"), (3, "east"), (3, "east")],
                primary_key=["stn_id"],
            ),
            make_table(
                "sensors",
                {
                    "sensor_id": "string",
                    "kind": "string",
                    "scale": "decimal",
                    "active": "boolean",
                },
                [
                    ("S-01", "temp", Decimal("12.25"), False),
                    ("S-02", "flow", Decimal("7.50"), True),
                    ("S-03", "level", Decimal("15.00"), True),
                ],
                primary_key=["sensor_id"],
            ),
            make_table(
                "readings",
                {
                    "reading_id": "integer",
                    "stn_id": "integer",
                    "taken_at": "timestamp",
                    "status": "string",
                },
                [
                    (100, 1, datetime(2026, 1, 4, 9, 30, tzinfo=UTC), "ok"),
                    (101, 1, datetime(2026, 1, 9, 12, 35, tzinfo=UTC), None),
                    (102, 3, datetime(2026, 1, 11, 12, 0, tzinfo=UTC), "ok"),
                ],
                primary_key=["reading_id"],
                foreign_keys=[
                    {
                        "columns": ["stn_id"],
                        "references": "stations",
                        "referenced_columns": ["stn_id"],
                    }
                ],
            ),
            make_table(
                "reading_lines",
                {
                    "reading_id": "integer",
                    "line_no": "integer",
                    "sensor_id": "string",
                    "quantity": "string",
                    "import_note": "string",
                },
                [
                    (100, 1, "S-01", "2", None),
                    (100, 2, "S-02", "1", None),
                    (101, 1, "S-01", "1", "note"),
                    (102, 1, "S-03", "3", None),
                ],
                primary_key=["reading_id", "line_no"],
                foreign_keys=[
                    {
                        "columns": ["reading_id"],
                        "references": "readings",
                        "referenced_columns": ["reading_id"],
                    },
                    {
                        "columns": ["sensor_id"],
                        "references": "sensors",
                        "referenced_columns": ["sensor_id"],
                    },
                ],
            ),
        ],
    )


def make_table(name: str, columns: dict[str, str], rows: list[tuple], **keys) -> TableData:
    """Build a table from ``{column: type}`` and row tuples."""
    schema = TableSchema(
        name=name, columns=[{"name": n, "type": t} for n, t in columns.items()], **keys
    )
    return TableData(schema, [dict(zip(columns, row, strict=True)) for row in rows])


def make_package(*tables: TableData, version: str = "v1", dataset: str = "network") -> bytes:
    return build_package(dataset=dataset, version=version, tables=tables)
