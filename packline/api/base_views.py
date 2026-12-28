from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from sqlalchemy import select

from packline.api.deps import DatasetDep, SessionDep, StorageDep
from packline.api.schemas import (
    BaseViewOut,
    BaseViewVersionOut,
    ExportIn,
    ExportOut,
    RowsOut,
)
from packline.catalog import (
    create_export,
    export_package_version,
    get_base_view,
    get_export,
    get_version,
    search_base_views,
    table_schema,
)
from packline.errors import NotFoundError
from packline.models import BaseViewVersion
from packline.tables.types import to_json

router = APIRouter(tags=["base views"])

_VIEW = "/datasets/{dataset}/base-views/{name}"


@router.get("/catalog/base-views")
def list_base_views(
    session: SessionDep,
    q: Annotated[str | None, Query(description="Matches view, dataset and table names")] = None,
    dataset: str | None = None,
) -> list[BaseViewOut]:
    views = search_base_views(session, query=q, dataset=dataset)
    return [BaseViewOut.build(view) for view in views]


@router.get(_VIEW)
def read_base_view(dataset: DatasetDep, name: str, session: SessionDep) -> BaseViewVersionOut:
    """The latest version of a base view."""
    return BaseViewVersionOut.build(get_version(session, get_base_view(session, dataset, name)))


@router.get(_VIEW + "/versions")
def list_versions(dataset: DatasetDep, name: str, session: SessionDep) -> list[BaseViewVersionOut]:
    view = get_base_view(session, dataset, name)
    statement = select(BaseViewVersion).where(BaseViewVersion.base_view_id == view.id)
    versions = session.scalars(statement.order_by(BaseViewVersion.version.desc()))
    return [BaseViewVersionOut.build(version) for version in versions]


@router.get(_VIEW + "/versions/{version}")
def read_version(
    dataset: DatasetDep, name: str, version: int, session: SessionDep
) -> BaseViewVersionOut:
    view = get_base_view(session, dataset, name)
    return BaseViewVersionOut.build(get_version(session, view, version))


@router.get(_VIEW + "/versions/{version}/tables/{table}/rows")
def read_rows(
    dataset: DatasetDep,
    name: str,
    version: int,
    table: str,
    session: SessionDep,
    storage: StorageDep,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RowsOut:
    found = get_version(session, get_base_view(session, dataset, name), version)
    entry = next((t for t in found.tables if t.name == table), None)
    if entry is None:
        raise NotFoundError(f"Base view {name} version {version} has no table {table}")
    rows = storage.read_view_table(found.id, table_schema(entry), limit=limit, offset=offset)
    return RowsOut(
        table=table,
        total=entry.row_count,
        limit=limit,
        offset=offset,
        rows=[{column: to_json(value) for column, value in row.items()} for row in rows],
    )


@router.post(_VIEW + "/exports", status_code=201)
def export_base_view(
    dataset: DatasetDep, name: str, body: ExportIn, session: SessionDep, storage: StorageDep
) -> ExportOut:
    version = get_version(session, get_base_view(session, dataset, name), body.version)
    export = create_export(
        session, storage, version, file_format=body.format, table_names=body.tables
    )
    return ExportOut.build(export)


@router.get("/exports/{export_id}")
def read_export(export_id: str, session: SessionDep) -> ExportOut:
    return ExportOut.build(get_export(session, export_id))


@router.get("/exports/{export_id}/download", response_class=FileResponse)
def download_export(export_id: str, session: SessionDep, storage: StorageDep) -> FileResponse:
    export = get_export(session, export_id)
    dataset = export.version.base_view.dataset.name
    return FileResponse(
        storage.export_path(export.id),
        media_type="application/zip",
        filename=f"{dataset}-{export_package_version(export.version)}.zip",
    )
