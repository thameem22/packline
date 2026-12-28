from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from packline.config import Settings
from packline.main import create_app
from packline.packages import PackageArchive
from packline.storage import Storage
from tests.conftest import SCHEMA, make_package, make_table, run, upload

VIEW = "/datasets/network/base-views/network_base"


def rows(client: TestClient, table: str, version: int = 1, **params) -> dict:
    response = client.get(f"{VIEW}/versions/{version}/tables/{table}/rows", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def small_package(version: str, station_ids: tuple[int | None, ...] = (1,)) -> bytes:
    """A package that fits the published schema without steps, leaving out optional columns."""
    return make_package(
        make_table(
            "stations",
            {"station_id": "integer", "zone": "string"},
            [(station_id, "north") for station_id in station_ids],
        ),
        make_table(
            "sensors",
            {
                "sensor_id": "string",
                "kind": "string",
                "scale": "integer",
                "active": "boolean",
            },
            [("S-01", "temp", 8, True)],
        ),
        make_table(
            "readings",
            {"reading_id": "integer", "station_id": "integer", "taken_at": "date"},
            [(200, 1, date(2026, 2, 1))],
        ),
        make_table(
            "reading_lines",
            {"reading_id": "integer", "line_no": "integer", "sensor_id": "string"},
            [(200, 1, "S-01")],
        ),
        version=version,
    )


def add_plain_pipeline(client: TestClient) -> None:
    body = {"name": "plain", "target_view": "network_base", "steps": []}
    assert client.post("/datasets/network/pipelines", json=body).status_code == 201


def view_schemas(settings: Settings) -> int:
    engine = create_engine(settings.database_url)
    with engine.connect() as connection:
        count = connection.scalar(
            text("SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'v\\_%' ESCAPE '\\'")
        )
    engine.dispose()
    return int(count or 0)


def test_package_to_base_view(network: TestClient) -> None:
    result = run(network)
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
    assert result["stages"][7]["notes"] == ["readings.site was missing and is null"]
    dedupe = result["stages"][1]
    assert dedupe["rows_in"] - dedupe["rows_out"] == 1

    view = network.get(VIEW).json()
    assert (view["version"], view["pipeline"]) == (1, "load_network")
    assert {t["name"]: t["row_count"] for t in view["tables"]} == {
        "stations": 3,
        "sensors": 3,
        "readings": 3,
        "reading_lines": 4,
    }
    readings = next(t for t in view["tables"] if t["name"] == "readings")
    assert readings["foreign_keys"] == [
        {
            "columns": ["station_id"],
            "references": "stations",
            "referenced_columns": ["station_id"],
        }
    ]


def test_rows_are_typed_and_paged(network: TestClient) -> None:
    run(network)
    page = rows(network, "readings", limit=1, offset=1)
    assert page["total"] == 3
    assert page["rows"] == [
        {
            "reading_id": 101,
            "station_id": 1,
            "taken_at": "2026-01-09T12:35:00+00:00",
            "status": "ok",
            "site": None,
        }
    ]
    sensor = rows(network, "sensors")["rows"][0]
    assert (sensor["scale"], sensor["active"]) == ("12.25", False)
    assert network.get(f"{VIEW}/versions/1/tables/nope/rows").status_code == 404


def test_each_run_adds_a_version_and_keeps_the_old_one(network: TestClient) -> None:
    run(network)
    add_plain_pipeline(network)
    upload(network, small_package("v2"))
    assert run(network, "v2", "plain")["published_version"] == 2

    assert rows(network, "stations", version=2)["total"] == 1
    assert [v["version"] for v in network.get(f"{VIEW}/versions").json()] == [2, 1]
    assert rows(network, "stations", version=1)["total"] == 3


def test_failed_run_leaves_the_latest_version_alone(
    network: TestClient, settings: Settings
) -> None:
    run(network)
    add_plain_pipeline(network)
    upload(network, small_package("bad", station_ids=(1, None)))
    result = run(network, "bad", "plain")

    assert result["status"] == "failed"
    assert result["published_version"] is None
    assert "stations.station_id has 1 null value(s)" in result["error"]
    assert [(s["name"], s["status"]) for s in result["stages"]] == [
        ("load_package", "succeeded"),
        ("adapt_schema", "succeeded"),
        ("check_integrity", "failed"),
        ("publish", "skipped"),
    ]
    assert network.get(VIEW).json()["version"] == 1
    assert view_schemas(settings) == 1
    assert network.get(f"/runs/{result['id']}").json() == result


def test_every_version_follows_the_published_schema(network: TestClient) -> None:
    published = network.get("/datasets/network/schema").json()["tables"]
    run(network)
    add_plain_pipeline(network)
    upload(network, small_package("v2"))
    run(network, "v2", "plain")

    for version in (1, 2):
        tables = network.get(f"{VIEW}/versions/{version}").json()["tables"]
        assert [{k: v for k, v in t.items() if k != "row_count"} for t in tables] == published
    assert rows(network, "readings", version=2)["rows"] == [
        {
            "reading_id": 200,
            "station_id": 1,
            "taken_at": "2026-02-01T00:00:00+00:00",
            "status": None,
            "site": None,
        }
    ]


def test_package_that_does_not_fit_the_schema_is_not_published(network: TestClient) -> None:
    add_plain_pipeline(network)
    result = run(network, "2026.01", "plain")  # the renames and the cast are left out
    assert result["status"] == "failed"
    assert "stations.station_id is required but missing" in result["error"]
    assert "reading_lines.quantity is string, expected integer" in result["error"]
    assert result["stages"][1]["status"] == "failed"
    assert network.get("/catalog/base-views").json() == []


def test_schema_is_published_once_and_needed_for_runs(client: TestClient) -> None:
    client.post("/datasets", json={"name": "network", "title": "N", "owner": "o"})
    upload(client, small_package("v1"))
    add_plain_pipeline(client)
    assert client.get("/datasets/network/schema").status_code == 404
    start = client.post("/datasets/network/pipelines/plain/runs", json={"package_version": "v1"})
    assert start.status_code == 404
    assert "no published schema" in start.json()["error"]["message"]

    readings_only = {"tables": [t for t in SCHEMA["tables"] if t["name"] == "readings"]}
    broken = client.post("/datasets/network/schema", json=readings_only)
    assert broken.status_code == 422
    assert broken.json()["error"]["code"] == "invalid_schema"

    assert client.post("/datasets/network/schema", json=SCHEMA).status_code == 201
    assert client.post("/datasets/network/schema", json=SCHEMA).status_code == 409
    assert run(client, "v1", "plain")["status"] == "succeeded"


def test_packages_and_exports_are_marked_as_full(network: TestClient) -> None:
    assert network.get("/datasets/network/packages/2026.01").json()["mode"] == "FL"
    run(network)
    export = network.post(f"{VIEW}/exports", json={}).json()
    assert export["mode"] == "FL"
    content = network.get(f"/exports/{export['id']}/download").content
    assert PackageArchive.open(content, max_unpacked_bytes=1_000_000).manifest.mode == "FL"


def test_storage_failure_while_publishing_rolls_back(
    network: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(Storage, "write_view", fail)
        result = run(network)
    assert result["status"] == "failed"
    assert "disk full" not in result["error"]
    assert network.get("/catalog/base-views").json() == []
    assert run(network)["published_version"] == 1


def test_run_keeps_the_steps_it_used(network: TestClient) -> None:
    before = run(network)
    body = {"target_view": "other_base", "steps": []}
    updated = network.put("/datasets/network/pipelines/load_network", json=body)
    assert updated.json()["steps"] == []
    after = network.get(f"/runs/{before['id']}").json()
    assert after["target_view"] == "network_base"
    assert len(after["steps"]) == 6


@pytest.mark.parametrize("file_format", ["csv", "jsonl"])
def test_export_can_be_uploaded_again(
    network: TestClient, settings: Settings, file_format: str
) -> None:
    run(network)
    export = network.post(f"{VIEW}/exports", json={"format": file_format})
    assert export.status_code == 201, export.text
    body = export.json()
    download = network.get(f"/exports/{body['id']}/download")
    assert download.headers["content-type"] == "application/zip"
    assert len(download.content) == body["size_bytes"]

    assert upload(network, download.content).json()["version"] == "network_base-v1"
    add_plain_pipeline(network)
    assert run(network, "network_base-v1", "plain")["published_version"] == 2
    first, second = (network.get(f"{VIEW}/versions/{n}").json()["tables"] for n in (1, 2))
    assert first == second
    for table in first:
        assert (
            rows(network, table["name"], version=1)["rows"]
            == rows(network, table["name"], version=2)["rows"]
        )


def test_export_of_some_tables(network: TestClient) -> None:
    run(network)
    refused = network.post(f"{VIEW}/exports", json={"tables": ["readings"]})
    assert refused.status_code == 422
    assert refused.json()["error"]["details"] == ["readings references stations"]

    export = network.post(f"{VIEW}/exports", json={"tables": ["readings", "stations"]}).json()
    content = network.get(f"/exports/{export['id']}/download").content
    archive = PackageArchive.open(content, max_unpacked_bytes=1_000_000)
    assert [t.name for t in archive.manifest.tables] == ["stations", "readings"]


def test_catalog_search(network: TestClient) -> None:
    run(network)

    def search(**params) -> list[str]:
        found = network.get("/catalog/base-views", params=params).json()
        return [view["name"] for view in found]

    assert search() == search(q="READING") == search(dataset="network") == ["network_base"]
    assert search(q="missing") == search(q="%") == search(dataset="other") == []


def test_uploads_are_validated(network: TestClient) -> None:
    table = make_table("t", {"a": "string"}, [])
    assert upload(network, make_package(table)).status_code == 201
    assert upload(network, make_package(table)).status_code == 409
    wrong = upload(network, make_package(table, version="v9", dataset="other"))
    assert wrong.json()["error"]["code"] == "invalid_package"
    assert upload(network, b"nope").status_code == 422
    assert len(network.get("/datasets/network/packages").json()) == 2


def test_upload_size_limit(settings: Settings) -> None:
    small = settings.model_copy(update={"max_package_bytes": 10})
    with TestClient(create_app(small)) as client:
        client.post("/datasets", json={"name": "network", "title": "N", "owner": "o"})
        assert upload(client, b"x" * 11).status_code == 413


def test_uploaded_package_can_be_downloaded(network: TestClient) -> None:
    content = make_package(make_table("t", {"a": "string"}, [("x",)]))
    upload(network, content)
    assert network.get("/datasets/network/packages/v1/download").content == content


def test_missing_and_duplicate_names(network: TestClient) -> None:
    for path in (
        "/datasets/nope",
        "/datasets/network/packages/nope",
        "/datasets/network/pipelines/nope",
        "/datasets/network/base-views/nope",
        "/runs/nope",
        "/exports/nope",
    ):
        response = network.get(path)
        assert response.status_code == 404, path
        assert response.json()["error"]["code"] == "not_found"
    again = {"name": "network", "title": "Network", "owner": "x"}
    assert network.post("/datasets", json=again).status_code == 409
    assert network.post("/datasets", json={**again, "name": "Bad Name"}).status_code == 422
    pipeline = {"name": "load_network", "target_view": "v", "steps": []}
    assert network.post("/datasets/network/pipelines", json=pipeline).status_code == 409


def test_catalog_survives_a_restart(settings: Settings, network: TestClient) -> None:
    run(network)
    with TestClient(create_app(settings)) as restarted:
        assert restarted.get(VIEW).json()["version"] == 1
        assert rows(restarted, "stations")["total"] == 3
