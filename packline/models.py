"""Catalog tables."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from packline.db import Base, UTCDateTime, new_id, utc_now


class Dataset(Base):
    __tablename__ = "dataset"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(63), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    owner: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)


class DatasetSchema(Base):
    """The tables a dataset promises to provide. Its base views follow this schema."""

    __tablename__ = "dataset_schema"

    dataset_id: Mapped[str] = mapped_column(ForeignKey("dataset.id"), primary_key=True)
    tables: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    published_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)


class Package(Base):
    """An uploaded dataset package. The archive itself lives in storage."""

    __tablename__ = "package"
    __table_args__ = (UniqueConstraint("dataset_id", "version"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("dataset.id"), index=True)
    version: Mapped[str] = mapped_column(String(100))
    mode: Mapped[str] = mapped_column(String(2))
    description: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    table_names: Mapped[list[str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)


class Pipeline(Base):
    __tablename__ = "pipeline"
    __table_args__ = (UniqueConstraint("dataset_id", "name"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("dataset.id"), index=True)
    name: Mapped[str] = mapped_column(String(63))
    description: Mapped[str | None] = mapped_column(Text)
    target_view: Mapped[str] = mapped_column(String(63))
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now, onupdate=utc_now)

    dataset: Mapped[Dataset] = relationship()


class PipelineRun(Base):
    """One execution. Keeps its own copy of the steps, since pipelines can change."""

    __tablename__ = "pipeline_run"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    pipeline_id: Mapped[str] = mapped_column(ForeignKey("pipeline.id"), index=True)
    package_id: Mapped[str] = mapped_column(ForeignKey("package.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="running")
    target_view: Mapped[str] = mapped_column(String(63))
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)

    pipeline: Mapped[Pipeline] = relationship()
    package: Mapped[Package] = relationship()
    stages: Mapped[list[RunStage]] = relationship(order_by="RunStage.position")
    published: Mapped[BaseViewVersion | None] = relationship(back_populates="run")


class RunStage(Base):
    __tablename__ = "run_stage"

    run_id: Mapped[str] = mapped_column(ForeignKey("pipeline_run.id"), primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(63))
    status: Mapped[str] = mapped_column(String(20))
    rows_in: Mapped[int | None]
    rows_out: Mapped[int | None]
    duration_ms: Mapped[int | None]
    notes: Mapped[list[str]] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text)


class BaseView(Base):
    """A named schema of related tables, published by pipelines."""

    __tablename__ = "base_view"
    __table_args__ = (UniqueConstraint("dataset_id", "name"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("dataset.id"), index=True)
    name: Mapped[str] = mapped_column(String(63))
    latest_version: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now, onupdate=utc_now)

    dataset: Mapped[Dataset] = relationship()


class BaseViewVersion(Base):
    """An immutable snapshot of a base view."""

    __tablename__ = "base_view_version"
    __table_args__ = (UniqueConstraint("base_view_id", "version"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    base_view_id: Mapped[str] = mapped_column(ForeignKey("base_view.id"), index=True)
    version: Mapped[int]
    run_id: Mapped[str] = mapped_column(ForeignKey("pipeline_run.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)

    base_view: Mapped[BaseView] = relationship()
    run: Mapped[PipelineRun] = relationship(back_populates="published")
    tables: Mapped[list[BaseViewTable]] = relationship(order_by="BaseViewTable.position")


class BaseViewTable(Base):
    __tablename__ = "base_view_table"
    __table_args__ = (UniqueConstraint("version_id", "name"),)

    version_id: Mapped[str] = mapped_column(ForeignKey("base_view_version.id"), primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(63), index=True)
    description: Mapped[str | None] = mapped_column(Text)
    columns: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    primary_key: Mapped[list[str]] = mapped_column(JSON)
    foreign_keys: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    row_count: Mapped[int]


class Export(Base):
    """A package built from a base view version."""

    __tablename__ = "export"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    version_id: Mapped[str] = mapped_column(ForeignKey("base_view_version.id"), index=True)
    file_format: Mapped[str] = mapped_column(String(10))
    table_names: Mapped[list[str]] = mapped_column(JSON)
    size_bytes: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)

    version: Mapped[BaseViewVersion] = relationship()
