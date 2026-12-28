from __future__ import annotations

from fastapi import APIRouter, File, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from packline.api.deps import DatasetDep, SessionDep, SettingsDep, StorageDep
from packline.api.schemas import DatasetIn, DatasetOut, PackageOut, SchemaIn, SchemaOut
from packline.catalog import get_dataset_schema, get_package, publish_schema, register_package
from packline.errors import ConflictError, PackageTooLargeError
from packline.models import Dataset, DatasetSchema, Package

router = APIRouter(prefix="/datasets", tags=["datasets"])


@router.post("", status_code=201, response_model=DatasetOut)
def create_dataset(body: DatasetIn, session: SessionDep) -> Dataset:
    dataset = Dataset(**body.model_dump())
    session.add(dataset)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(f"Dataset {body.name} already exists") from exc
    return dataset


@router.get("", response_model=list[DatasetOut])
def list_datasets(session: SessionDep) -> list[Dataset]:
    return list(session.scalars(select(Dataset).order_by(Dataset.name)))


@router.get("/{dataset}", response_model=DatasetOut)
def read_dataset(dataset: DatasetDep) -> Dataset:
    return dataset


@router.post("/{dataset}/schema", status_code=201, response_model=SchemaOut)
def create_schema(dataset: DatasetDep, body: SchemaIn, session: SessionDep) -> DatasetSchema:
    """Publish the schema that this dataset's base views are built on."""
    return publish_schema(session, dataset, body.tables)


@router.get("/{dataset}/schema", response_model=SchemaOut)
def read_schema(dataset: DatasetDep, session: SessionDep) -> DatasetSchema:
    return get_dataset_schema(session, dataset)


@router.post("/{dataset}/packages", status_code=201, response_model=PackageOut)
def upload_package(
    dataset: DatasetDep,
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    file: UploadFile = File(description="A dataset package (.zip)"),
) -> Package:
    content = file.file.read(settings.max_package_bytes + 1)
    if len(content) > settings.max_package_bytes:
        raise PackageTooLargeError(f"Packages can be at most {settings.max_package_bytes} bytes")
    return register_package(
        session, storage, dataset, content, max_unpacked_bytes=settings.max_unpacked_bytes
    )


@router.get("/{dataset}/packages", response_model=list[PackageOut])
def list_packages(dataset: DatasetDep, session: SessionDep) -> list[Package]:
    statement = select(Package).where(Package.dataset_id == dataset.id)
    return list(session.scalars(statement.order_by(Package.created_at.desc())))


@router.get("/{dataset}/packages/{version}", response_model=PackageOut)
def read_package(dataset: DatasetDep, version: str, session: SessionDep) -> Package:
    return get_package(session, dataset, version)


@router.get("/{dataset}/packages/{version}/download", response_class=FileResponse)
def download_package(
    dataset: DatasetDep, version: str, session: SessionDep, storage: StorageDep
) -> FileResponse:
    package = get_package(session, dataset, version)
    return FileResponse(
        storage.package_path(package.id),
        media_type="application/zip",
        filename=f"{dataset.name}-{package.version}.zip",
    )
