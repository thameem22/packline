from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from packline.config import Settings
from packline.main import create_app
from packline.packages import build_package, pack_directory
from packline.tables import TableData, TableSchema

RETAIL = Path(__file__).parent.parent / "examples" / "retail"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", database_url=None, _env_file=None)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def retail(client: TestClient) -> TestClient:
    """A client with the example dataset, schema, package and pipeline already in place."""
    created = client.post(
        "/datasets", json={"name": "retail", "title": "Retail", "owner": "shop-team"}
    )
    assert created.status_code == 201, created.text
    schema = json.loads((RETAIL / "schema.json").read_text(encoding="utf-8"))
    published = client.post("/datasets/retail/schema", json=schema)
    assert published.status_code == 201, published.text
    _, content = pack_directory(RETAIL)
    uploaded = upload(client, content)
    assert uploaded.status_code == 201, uploaded.text
    pipeline = json.loads((RETAIL / "pipeline.json").read_text(encoding="utf-8"))
    defined = client.post("/datasets/retail/pipelines", json=pipeline)
    assert defined.status_code == 201, defined.text
    return client


def upload(client: TestClient, content: bytes, dataset: str = "retail"):
    return client.post(f"/datasets/{dataset}/packages", files={"file": ("package.zip", content)})


def run(client: TestClient, version: str = "2026.01", pipeline: str = "load_retail") -> dict:
    response = client.post(
        f"/datasets/retail/pipelines/{pipeline}/runs", json={"package_version": version}
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_table(name: str, columns: dict[str, str], rows: list[tuple], **keys) -> TableData:
    """Build a table from ``{column: type}`` and row tuples."""
    schema = TableSchema(
        name=name, columns=[{"name": n, "type": t} for n, t in columns.items()], **keys
    )
    return TableData(schema, [dict(zip(columns, row, strict=True)) for row in rows])


def make_package(*tables: TableData, version: str = "v1", dataset: str = "retail") -> bytes:
    return build_package(dataset=dataset, version=version, tables=tables)
