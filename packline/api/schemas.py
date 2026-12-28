"""Request and response bodies."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from packline.catalog import export_package_version, table_schema
from packline.models import BaseView, BaseViewVersion, Export, PipelineRun
from packline.packages import ExportMode, FileFormat
from packline.pipelines import Step
from packline.tables import TableSchema
from packline.tables.schema import Identifier


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class DatasetIn(BaseModel):
    name: Identifier
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None
    owner: str = Field(min_length=1, max_length=200)


class DatasetOut(_Out):
    name: str
    title: str
    description: str | None
    owner: str
    created_at: datetime


class SchemaIn(BaseModel):
    tables: list[TableSchema] = Field(min_length=1)


class SchemaOut(_Out):
    tables: list[TableSchema]
    published_at: datetime


class PackageOut(_Out):
    version: str
    mode: ExportMode
    description: str | None
    size_bytes: int
    sha256: str
    table_names: list[str]
    created_at: datetime


class PipelineUpdate(BaseModel):
    description: str | None = None
    target_view: Identifier
    steps: list[Step] = Field(default_factory=list)

    def values(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class PipelineIn(PipelineUpdate):
    name: Identifier


class PipelineOut(_Out):
    name: str
    description: str | None
    target_view: str
    steps: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime


class RunIn(BaseModel):
    package_version: str


class StageOut(_Out):
    position: int
    name: str
    status: str
    rows_in: int | None
    rows_out: int | None
    duration_ms: int | None
    notes: list[str]
    error: str | None


class RunOut(BaseModel):
    id: str
    pipeline: str
    package_version: str
    target_view: str
    status: str
    error: str | None
    published_version: int | None
    started_at: datetime
    finished_at: datetime | None
    steps: list[dict[str, Any]]
    stages: list[StageOut]

    @classmethod
    def build(cls, run: PipelineRun) -> RunOut:
        return cls(
            id=run.id,
            pipeline=run.pipeline.name,
            package_version=run.package.version,
            target_view=run.target_view,
            status=run.status,
            error=run.error,
            published_version=run.published.version if run.published else None,
            started_at=run.started_at,
            finished_at=run.finished_at,
            steps=run.steps,
            stages=[StageOut.model_validate(stage) for stage in run.stages],
        )


class BaseViewOut(BaseModel):
    dataset: str
    name: str
    latest_version: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def build(cls, view: BaseView) -> BaseViewOut:
        return cls(
            dataset=view.dataset.name,
            name=view.name,
            latest_version=view.latest_version,
            created_at=view.created_at,
            updated_at=view.updated_at,
        )


class BaseViewTableOut(TableSchema):
    row_count: int


class BaseViewVersionOut(BaseModel):
    dataset: str
    base_view: str
    version: int
    run_id: str
    pipeline: str
    package_version: str
    created_at: datetime
    tables: list[BaseViewTableOut]

    @classmethod
    def build(cls, version: BaseViewVersion) -> BaseViewVersionOut:
        return cls(
            dataset=version.base_view.dataset.name,
            base_view=version.base_view.name,
            version=version.version,
            run_id=version.run_id,
            pipeline=version.run.pipeline.name,
            package_version=version.run.package.version,
            created_at=version.created_at,
            tables=[
                BaseViewTableOut(**table_schema(t).model_dump(), row_count=t.row_count)
                for t in version.tables
            ],
        )


class RowsOut(BaseModel):
    table: str
    total: int
    limit: int
    offset: int
    rows: list[dict[str, Any]]


class ExportIn(BaseModel):
    version: int | None = Field(default=None, ge=1, description="Defaults to the latest version")
    format: FileFormat = FileFormat.CSV
    tables: list[Identifier] | None = Field(default=None, min_length=1)


class ExportOut(BaseModel):
    id: str
    dataset: str
    base_view: str
    version: int
    package_version: str
    mode: ExportMode = ExportMode.FULL
    format: FileFormat
    tables: list[str]
    size_bytes: int
    sha256: str
    created_at: datetime

    @classmethod
    def build(cls, export: Export) -> ExportOut:
        view = export.version.base_view
        return cls(
            id=export.id,
            dataset=view.dataset.name,
            base_view=view.name,
            version=export.version.version,
            package_version=export_package_version(export.version),
            format=export.file_format,
            tables=export.table_names,
            size_bytes=export.size_bytes,
            sha256=export.sha256,
            created_at=export.created_at,
        )
