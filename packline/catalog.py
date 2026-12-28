"""Catalog lookups, package registration, publishing and exports."""

from __future__ import annotations

import hashlib

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from packline.db import new_id
from packline.errors import ConflictError, ExportError, NotFoundError, PackageError
from packline.models import (
    BaseView,
    BaseViewTable,
    BaseViewVersion,
    Dataset,
    DatasetSchema,
    Export,
    Package,
    Pipeline,
    PipelineRun,
)
from packline.packages import FileFormat, PackageArchive, build_package
from packline.storage import Storage
from packline.tables import TableData, TableSchema, check_schema_set

# --- lookups -----------------------------------------------------------------


def get_dataset(session: Session, name: str) -> Dataset:
    dataset = session.scalar(select(Dataset).where(Dataset.name == name))
    if dataset is None:
        raise NotFoundError(f"Dataset {name} does not exist")
    return dataset


def get_dataset_schema(session: Session, dataset: Dataset) -> DatasetSchema:
    schema = session.get(DatasetSchema, dataset.id)
    if schema is None:
        raise NotFoundError(f"Dataset {dataset.name} has no published schema")
    return schema


def get_package(session: Session, dataset: Dataset, version: str) -> Package:
    package = session.scalar(
        select(Package).where(Package.dataset_id == dataset.id, Package.version == version)
    )
    if package is None:
        raise NotFoundError(f"Dataset {dataset.name} has no package {version}")
    return package


def get_pipeline(session: Session, dataset: Dataset, name: str) -> Pipeline:
    pipeline = session.scalar(
        select(Pipeline).where(Pipeline.dataset_id == dataset.id, Pipeline.name == name)
    )
    if pipeline is None:
        raise NotFoundError(f"Dataset {dataset.name} has no pipeline {name}")
    return pipeline


def get_run(session: Session, run_id: str) -> PipelineRun:
    run = session.get(PipelineRun, run_id)
    if run is None:
        raise NotFoundError(f"Run {run_id} does not exist")
    return run


def get_base_view(session: Session, dataset: Dataset, name: str) -> BaseView:
    view = session.scalar(
        select(BaseView).where(BaseView.dataset_id == dataset.id, BaseView.name == name)
    )
    if view is None:
        raise NotFoundError(f"Dataset {dataset.name} has no base view {name}")
    return view


def get_version(session: Session, view: BaseView, number: int | None = None) -> BaseViewVersion:
    """Return a version of a base view, or the latest one."""
    number = view.latest_version if number is None else number
    version = session.scalar(
        select(BaseViewVersion).where(
            BaseViewVersion.base_view_id == view.id, BaseViewVersion.version == number
        )
    )
    if version is None:
        raise NotFoundError(f"Base view {view.name} has no version {number}")
    return version


def get_export(session: Session, export_id: str) -> Export:
    export = session.get(Export, export_id)
    if export is None:
        raise NotFoundError(f"Export {export_id} does not exist")
    return export


def search_base_views(
    session: Session, *, query: str | None = None, dataset: str | None = None
) -> list[BaseView]:
    """List base views, matching ``query`` on view, dataset or latest table names."""
    statement = select(BaseView).join(BaseView.dataset).order_by(Dataset.name, BaseView.name)
    if dataset:
        statement = statement.where(Dataset.name == dataset)
    if query:
        has_table = (
            select(BaseViewTable.name)
            .join(BaseViewVersion, BaseViewVersion.id == BaseViewTable.version_id)
            .where(
                BaseViewVersion.base_view_id == BaseView.id,
                BaseViewVersion.version == BaseView.latest_version,
                BaseViewTable.name.icontains(query, autoescape=True),
            )
            .exists()
        )
        statement = statement.where(
            or_(
                BaseView.name.icontains(query, autoescape=True),
                Dataset.name.icontains(query, autoescape=True),
                has_table,
            )
        )
    return list(session.scalars(statement))


def table_schema(table: BaseViewTable) -> TableSchema:
    return TableSchema(
        name=table.name,
        description=table.description,
        columns=table.columns,
        primary_key=table.primary_key,
        foreign_keys=table.foreign_keys,
    )


# --- dataset schemas ---------------------------------------------------------


def publish_schema(session: Session, dataset: Dataset, tables: list[TableSchema]) -> DatasetSchema:
    """Publish the schema of a dataset. This can be done once."""
    check_schema_set(tables)
    name = dataset.name
    schema = DatasetSchema(
        dataset_id=dataset.id, tables=[table.model_dump(mode="json") for table in tables]
    )
    session.add(schema)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(f"Dataset {name} already has a published schema") from exc
    return schema


# --- packages ----------------------------------------------------------------


def register_package(
    session: Session,
    storage: Storage,
    dataset: Dataset,
    content: bytes,
    *,
    max_unpacked_bytes: int,
) -> Package:
    manifest = PackageArchive.open(content, max_unpacked_bytes=max_unpacked_bytes).manifest
    if manifest.dataset != dataset.name:
        raise PackageError(
            f"Package is for dataset {manifest.dataset}, but was uploaded to {dataset.name}"
        )
    package = Package(
        id=new_id(),
        dataset_id=dataset.id,
        version=manifest.version,
        mode=manifest.mode,
        description=manifest.description,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        table_names=[table.name for table in manifest.tables],
    )
    session.add(package)
    path = storage.package_path(package.id)
    try:
        session.flush()
        storage.write_file(path, content)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        path.unlink(missing_ok=True)
        raise ConflictError(
            f"Dataset {dataset.name} already has package {manifest.version}"
        ) from exc
    except Exception:
        session.rollback()
        path.unlink(missing_ok=True)
        raise
    return package


# --- publishing --------------------------------------------------------------


def publish_version(
    session: Session,
    storage: Storage,
    *,
    dataset_id: str,
    view_name: str,
    run_id: str,
    tables: dict[str, TableData],
) -> BaseViewVersion:
    """Add the next version of a base view. The caller commits."""
    view = session.scalar(
        select(BaseView).where(BaseView.dataset_id == dataset_id, BaseView.name == view_name)
    )
    if view is None:
        view = BaseView(id=new_id(), dataset_id=dataset_id, name=view_name, latest_version=0)
        session.add(view)
    view.latest_version += 1
    version = BaseViewVersion(
        id=new_id(), base_view_id=view.id, version=view.latest_version, run_id=run_id
    )
    try:
        session.flush()  # creates the view before the version that points to it
        session.add(version)
        session.flush()
    except IntegrityError as exc:
        raise ConflictError(f"Another run published {view_name} at the same time") from exc

    for position, table in enumerate(tables.values(), start=1):
        schema = table.schema.model_dump(mode="json")
        session.add(
            BaseViewTable(
                version_id=version.id, position=position, row_count=len(table.rows), **schema
            )
        )
    session.flush()
    storage.write_view(version.id, tables.values())
    return version


# --- exports -----------------------------------------------------------------


def export_package_version(version: BaseViewVersion) -> str:
    return f"{version.base_view.name}-v{version.version}"


def create_export(
    session: Session,
    storage: Storage,
    version: BaseViewVersion,
    *,
    file_format: FileFormat,
    table_names: list[str] | None = None,
) -> Export:
    """Build a package from a base view version, optionally with only some tables."""
    schemas = {table.name: table_schema(table) for table in version.tables}
    if table_names is not None:
        unknown = [name for name in table_names if name not in schemas]
        if unknown:
            raise ExportError("Base view has no such tables", unknown)
        wanted = set(table_names)
        missing = sorted(
            {
                f"{name} references {fk.references}"
                for name in wanted
                for fk in schemas[name].foreign_keys
                if fk.references not in wanted
            }
        )
        if missing:
            raise ExportError("Selected tables reference tables that are not selected", missing)
        schemas = {name: schema for name, schema in schemas.items() if name in wanted}

    view = version.base_view
    content = build_package(
        dataset=view.dataset.name,
        version=export_package_version(version),
        description=f"Export of base view {view.name}, version {version.version}",
        file_format=file_format,
        tables=(
            TableData(schema, storage.read_view_table(version.id, schema))
            for schema in schemas.values()
        ),
    )
    export = Export(
        id=new_id(),
        version_id=version.id,
        file_format=file_format,
        table_names=list(schemas),
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )
    path = storage.export_path(export.id)
    storage.write_file(path, content)
    session.add(export)
    try:
        session.commit()
    except Exception:
        session.rollback()
        path.unlink(missing_ok=True)
        raise
    return export
