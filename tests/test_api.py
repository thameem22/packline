from __future__ import annotations

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from packline.config import Settings
from packline.main import create_app
from packline.packages import PackageArchive
from packline.storage import Storage
from tests.conftest import RETAIL, make_package, make_table, run, upload

VIEW = "/datasets/retail/base-views/retail_base"


def rows(client: TestClient, table: str, version: int = 1, **params) -> dict:
    response = client.get(f"{VIEW}/versions/{version}/tables/{table}/rows", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def small_package(version: str, customer_ids: tuple[int | None, ...] = (1,)) -> bytes:
    """A package that fits the published schema without steps, leaving out optional columns."""
    return make_package(
        make_table(
            "customers",
            {"customer_id": "integer", "full_name": "string"},
            [(customer_id, "Someone") for customer_id in customer_ids],
        ),
        make_table(
            "products",
            {
                "product_id": "string",
                "title": "string",
                "unit_price": "integer",
                "active": "boolean",
            },
            [("MUG-01", "Mug", 8, True)],
        ),
        make_table(
            "orders",
            {"order_id": "integer", "customer_id": "integer", "ordered_at": "date"},
            [(200, 1, date(2026, 2, 1))],
        ),
        make_table(
            "order_lines",
            {"order_id": "integer", "line_no": "integer", "product_id": "string"},
            [(200, 1, "MUG-01")],
        ),
        version=version,
    )


def add_plain_pipeline(client: TestClient) -> None:
    body = {"name": "plain", "target_view": "retail_base", "steps": []}
    assert client.post("/datasets/retail/pipelines", json=body).status_code == 201


def test_package_to_base_view(retail: TestClient) -> None:
    result = run(retail)
    assert result["status"] == "succeeded", result["error"]
    assert result["published_version"] == 1
    assert [stage["name"] for stage in result["stages"]] == [
        "load_package",
        "deduplicate",
        "rename_columns",
        "rename_columns",
        "fill_nulls",
        "cast_column",
        "drop_columns",
        "adapt_schema",
        "check_integrity",
        "publish",
    ]
    assert result["stages"][7]["notes"] == ["orders.channel was missing and is null"]
    dedupe = result["stages"][1]
    assert dedupe["rows_in"] - dedupe["rows_out"] == 1

    view = retail.get(VIEW).json()
    assert (view["version"], view["pipeline"]) == (1, "load_retail")
    assert {t["name"]: t["row_count"] for t in view["tables"]} == {
        "customers": 3,
        "products": 3,
        "orders": 3,
        "order_lines": 4,
    }
    orders = next(t for t in view["tables"] if t["name"] == "orders")
    assert orders["foreign_keys"] == [
        {
            "columns": ["customer_id"],
            "references": "customers",
            "referenced_columns": ["customer_id"],
        }
    ]


def test_rows_are_typed_and_paged(retail: TestClient) -> None:
    run(retail)
    page = rows(retail, "orders", limit=1, offset=1)
    assert page["total"] == 3
    assert page["rows"] == [
        {
            "order_id": 101,
            "customer_id": 1,
            "ordered_at": "2026-01-09T12:35:00+00:00",
            "status": "pending",
            "channel": None,
        }
    ]
    product = rows(retail, "products")["rows"][0]
    assert (product["unit_price"], product["active"]) == ("12.25", False)
    assert retail.get(f"{VIEW}/versions/1/tables/nope/rows").status_code == 404


def test_each_run_adds_a_version_and_keeps_the_old_one(retail: TestClient) -> None:
    run(retail)
    add_plain_pipeline(retail)
    upload(retail, small_package("v2"))
    assert run(retail, "v2", "plain")["published_version"] == 2

    assert rows(retail, "customers", version=2)["total"] == 1
    assert [v["version"] for v in retail.get(f"{VIEW}/versions").json()] == [2, 1]
    assert rows(retail, "customers", version=1)["total"] == 3


def test_failed_run_leaves_the_latest_version_alone(retail: TestClient, settings: Settings) -> None:
    run(retail)
    add_plain_pipeline(retail)
    upload(retail, small_package("bad", customer_ids=(1, None)))
    result = run(retail, "bad", "plain")

    assert result["status"] == "failed"
    assert result["published_version"] is None
    assert "customers.customer_id has 1 null value(s)" in result["error"]
    assert [(s["name"], s["status"]) for s in result["stages"]] == [
        ("load_package", "succeeded"),
        ("adapt_schema", "succeeded"),
        ("check_integrity", "failed"),
        ("publish", "skipped"),
    ]
    assert retail.get(VIEW).json()["version"] == 1
    assert len(list((settings.data_dir / "views").iterdir())) == 1
    assert retail.get(f"/runs/{result['id']}").json() == result


def test_every_version_follows_the_published_schema(retail: TestClient) -> None:
    published = retail.get("/datasets/retail/schema").json()["tables"]
    run(retail)
    add_plain_pipeline(retail)
    upload(retail, small_package("v2"))
    run(retail, "v2", "plain")

    for version in (1, 2):
        tables = retail.get(f"{VIEW}/versions/{version}").json()["tables"]
        assert [{k: v for k, v in t.items() if k != "row_count"} for t in tables] == published
    assert rows(retail, "orders", version=2)["rows"] == [
        {
            "order_id": 200,
            "customer_id": 1,
            "ordered_at": "2026-02-01T00:00:00+00:00",
            "status": None,
            "channel": None,
        }
    ]


def test_package_that_does_not_fit_the_schema_is_not_published(retail: TestClient) -> None:
    add_plain_pipeline(retail)
    result = run(retail, "2026.01", "plain")  # the renames and the cast are left out
    assert result["status"] == "failed"
    assert "customers.customer_id is required but missing" in result["error"]
    assert "order_lines.quantity is string, expected integer" in result["error"]
    assert result["stages"][1]["status"] == "failed"
    assert retail.get("/catalog/base-views").json() == []


def test_schema_is_published_once_and_needed_for_runs(client: TestClient) -> None:
    client.post("/datasets", json={"name": "retail", "title": "R", "owner": "o"})
    upload(client, small_package("v1"))
    add_plain_pipeline(client)
    assert client.get("/datasets/retail/schema").status_code == 404
    start = client.post("/datasets/retail/pipelines/plain/runs", json={"package_version": "v1"})
    assert start.status_code == 404
    assert "no published schema" in start.json()["error"]["message"]

    schema = json.loads((RETAIL / "schema.json").read_text(encoding="utf-8"))
    orders_only = {"tables": [t for t in schema["tables"] if t["name"] == "orders"]}
    broken = client.post("/datasets/retail/schema", json=orders_only)
    assert broken.status_code == 422
    assert broken.json()["error"]["code"] == "invalid_schema"

    assert client.post("/datasets/retail/schema", json=schema).status_code == 201
    assert client.post("/datasets/retail/schema", json=schema).status_code == 409
    assert run(client, "v1", "plain")["status"] == "succeeded"


def test_packages_and_exports_are_marked_as_full(retail: TestClient) -> None:
    assert retail.get("/datasets/retail/packages/2026.01").json()["mode"] == "FL"
    run(retail)
    export = retail.post(f"{VIEW}/exports", json={}).json()
    assert export["mode"] == "FL"
    content = retail.get(f"/exports/{export['id']}/download").content
    assert PackageArchive.open(content, max_unpacked_bytes=1_000_000).manifest.mode == "FL"


def test_storage_failure_while_publishing_rolls_back(
    retail: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(Storage, "write_view", fail)
        result = run(retail)
    assert result["status"] == "failed"
    assert "disk full" not in result["error"]
    assert retail.get("/catalog/base-views").json() == []
    assert run(retail)["published_version"] == 1


def test_run_keeps_the_steps_it_used(retail: TestClient) -> None:
    before = run(retail)
    body = {"target_view": "other_base", "steps": []}
    updated = retail.put("/datasets/retail/pipelines/load_retail", json=body)
    assert updated.json()["steps"] == []
    after = retail.get(f"/runs/{before['id']}").json()
    assert after["target_view"] == "retail_base"
    assert len(after["steps"]) == 6


@pytest.mark.parametrize("file_format", ["csv", "jsonl"])
def test_export_can_be_uploaded_again(
    retail: TestClient, settings: Settings, file_format: str
) -> None:
    run(retail)
    export = retail.post(f"{VIEW}/exports", json={"format": file_format})
    assert export.status_code == 201, export.text
    body = export.json()
    download = retail.get(f"/exports/{body['id']}/download")
    assert download.headers["content-type"] == "application/zip"
    assert len(download.content) == body["size_bytes"]

    assert upload(retail, download.content).json()["version"] == "retail_base-v1"
    add_plain_pipeline(retail)
    assert run(retail, "retail_base-v1", "plain")["published_version"] == 2
    first, second = (retail.get(f"{VIEW}/versions/{n}").json()["tables"] for n in (1, 2))
    assert first == second
    for table in first:
        assert (
            rows(retail, table["name"], version=1)["rows"]
            == rows(retail, table["name"], version=2)["rows"]
        )


def test_export_of_some_tables(retail: TestClient) -> None:
    run(retail)
    refused = retail.post(f"{VIEW}/exports", json={"tables": ["orders"]})
    assert refused.status_code == 422
    assert refused.json()["error"]["details"] == ["orders references customers"]

    export = retail.post(f"{VIEW}/exports", json={"tables": ["orders", "customers"]}).json()
    content = retail.get(f"/exports/{export['id']}/download").content
    archive = PackageArchive.open(content, max_unpacked_bytes=1_000_000)
    assert [t.name for t in archive.manifest.tables] == ["customers", "orders"]


def test_catalog_search(retail: TestClient) -> None:
    run(retail)

    def search(**params) -> list[str]:
        found = retail.get("/catalog/base-views", params=params).json()
        return [view["name"] for view in found]

    assert search() == search(q="ORDER_l") == search(dataset="retail") == ["retail_base"]
    assert search(q="missing") == search(q="%") == search(dataset="other") == []


def test_uploads_are_validated(retail: TestClient) -> None:
    table = make_table("t", {"a": "string"}, [])
    assert upload(retail, make_package(table)).status_code == 201
    assert upload(retail, make_package(table)).status_code == 409
    wrong = upload(retail, make_package(table, version="v9", dataset="other"))
    assert wrong.json()["error"]["code"] == "invalid_package"
    assert upload(retail, b"nope").status_code == 422
    assert len(retail.get("/datasets/retail/packages").json()) == 2


def test_upload_size_limit(settings: Settings) -> None:
    small = settings.model_copy(update={"max_package_bytes": 10})
    with TestClient(create_app(small)) as client:
        client.post("/datasets", json={"name": "retail", "title": "R", "owner": "o"})
        assert upload(client, b"x" * 11).status_code == 413


def test_uploaded_package_can_be_downloaded(retail: TestClient) -> None:
    content = make_package(make_table("t", {"a": "string"}, [("x",)]))
    upload(retail, content)
    assert retail.get("/datasets/retail/packages/v1/download").content == content


def test_missing_and_duplicate_names(retail: TestClient) -> None:
    for path in (
        "/datasets/nope",
        "/datasets/retail/packages/nope",
        "/datasets/retail/pipelines/nope",
        "/datasets/retail/base-views/nope",
        "/runs/nope",
        "/exports/nope",
    ):
        response = retail.get(path)
        assert response.status_code == 404, path
        assert response.json()["error"]["code"] == "not_found"
    again = {"name": "retail", "title": "Retail", "owner": "x"}
    assert retail.post("/datasets", json=again).status_code == 409
    assert retail.post("/datasets", json={**again, "name": "Bad Name"}).status_code == 422
    pipeline = {"name": "load_retail", "target_view": "v", "steps": []}
    assert retail.post("/datasets/retail/pipelines", json=pipeline).status_code == 409


def test_catalog_survives_a_restart(settings: Settings, retail: TestClient) -> None:
    run(retail)
    with TestClient(create_app(settings)) as restarted:
        assert restarted.get(VIEW).json()["version"] == 1
        assert rows(restarted, "customers")["total"] == 3
