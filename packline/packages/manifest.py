"""The ``manifest.yaml`` at the root of every dataset package."""

from __future__ import annotations

from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Literal, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from packline.errors import PackageError, SchemaError
from packline.tables import TableSchema, check_schema_set
from packline.tables.schema import Identifier

MANIFEST_NAME = "manifest.yaml"
FORMAT_VERSION = "packline/v1"

PackageVersion = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")]


class FileFormat(StrEnum):
    CSV = "csv"
    JSONL = "jsonl"


class ExportMode(StrEnum):
    """What a package holds, relative to the dataset it was exported from."""

    FULL = "FL"  # every row of every table


class PackageTable(TableSchema):
    """A table schema plus where its rows live inside the package."""

    file: str
    format: FileFormat = FileFormat.CSV
    null_value: str = ""  # CSV only: the text that stands for null
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = None

    @field_validator("file")
    @classmethod
    def _relative_path(cls, value: str) -> str:
        path = PurePosixPath(value)
        if not value or "\\" in value or path.is_absolute() or ".." in path.parts:
            raise ValueError("file must be a relative path inside the package")
        return str(path)

    def to_schema(self) -> TableSchema:
        return TableSchema(**self.model_dump(include=set(TableSchema.model_fields)))


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["packline/v1"] = FORMAT_VERSION
    dataset: Identifier
    version: PackageVersion
    mode: ExportMode = ExportMode.FULL
    description: str | None = None
    tables: list[PackageTable] = Field(min_length=1)

    @model_validator(mode="after")
    def _one_file_per_table(self) -> Self:
        files = [table.file for table in self.tables]
        if len(set(files)) != len(files):
            raise ValueError("each table needs its own file")
        return self

    @classmethod
    def parse(cls, text: str) -> Manifest:
        try:
            raw = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise PackageError(f"{MANIFEST_NAME} is not valid YAML", [str(exc)]) from exc
        try:
            manifest = cls.model_validate(raw)
            check_schema_set(manifest.tables)
        except ValidationError as exc:
            details = [
                f"{'.'.join(str(part) for part in error['loc']) or 'manifest'}: {error['msg']}"
                for error in exc.errors()
            ]
            raise PackageError(f"{MANIFEST_NAME} is not valid", details) from exc
        except SchemaError as exc:
            raise PackageError(f"{MANIFEST_NAME} is not valid", exc.details) from exc
        return manifest

    def dump(self) -> str:
        data = self.model_dump(mode="json", exclude_none=True)
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
