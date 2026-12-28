"""Open and build package archives (zip files with a manifest)."""

from __future__ import annotations

import hashlib
import io
import zipfile
import zlib
from collections.abc import Iterable
from pathlib import Path

from packline.errors import PackageError, PackageTooLargeError
from packline.packages.formats import EXPORT_NULL, read_rows, write_rows
from packline.packages.manifest import MANIFEST_NAME, FileFormat, Manifest, PackageTable
from packline.tables import TableData

# A fixed timestamp keeps builds of the same content byte-for-byte identical.
_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)


class PackageArchive:
    """A validated package. Files are read in memory and never extracted to disk."""

    def __init__(self, manifest: Manifest, files: dict[str, bytes]) -> None:
        self.manifest = manifest
        self._files = files

    @classmethod
    def open(cls, content: bytes, *, max_unpacked_bytes: int) -> PackageArchive:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                unpacked = sum(info.file_size for info in archive.infolist())
                if unpacked > max_unpacked_bytes:
                    raise PackageTooLargeError(
                        f"Package unpacks to {unpacked} bytes; the limit is {max_unpacked_bytes}"
                    )
                names = set(archive.namelist())
                if MANIFEST_NAME not in names:
                    raise PackageError(f"Package has no {MANIFEST_NAME} at its root")
                try:
                    manifest_text = archive.read(MANIFEST_NAME).decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise PackageError(f"{MANIFEST_NAME} is not UTF-8") from exc
                manifest = Manifest.parse(manifest_text)
                missing = [t.file for t in manifest.tables if t.file not in names]
                if missing:
                    raise PackageError("Package is missing files", missing)
                files = {table.file: archive.read(table.file) for table in manifest.tables}
        except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError) as exc:
            # RuntimeError covers encrypted entries, NotImplementedError odd compression.
            raise PackageError("Package is not a readable zip file", [str(exc)]) from exc

        changed = [
            table.file
            for table in manifest.tables
            if table.sha256 and hashlib.sha256(files[table.file]).hexdigest() != table.sha256
        ]
        if changed:
            raise PackageError("Checksums do not match", changed)
        return cls(manifest, files)

    def read_tables(self) -> dict[str, TableData]:
        return {
            table.name: TableData(table.to_schema(), read_rows(self._files[table.file], table))
            for table in self.manifest.tables
        }


def build_package(
    *,
    dataset: str,
    version: str,
    tables: Iterable[TableData],
    file_format: FileFormat = FileFormat.CSV,
    description: str | None = None,
) -> bytes:
    """Build a package from tables held in memory."""
    files: dict[str, bytes] = {}
    entries: list[PackageTable] = []
    for table in tables:
        path = f"tables/{table.name}.{file_format}"
        files[path] = write_rows(table, file_format)
        entries.append(
            PackageTable(
                **table.schema.model_dump(),
                file=path,
                format=file_format,
                null_value=EXPORT_NULL if file_format is FileFormat.CSV else "",
                sha256=hashlib.sha256(files[path]).hexdigest(),
            )
        )
    manifest = Manifest(dataset=dataset, version=version, description=description, tables=entries)
    return _zip(manifest, files)


def pack_directory(directory: Path) -> tuple[Manifest, bytes]:
    """Build a package from a folder holding a manifest and its table files."""
    manifest_path = directory / MANIFEST_NAME
    if not manifest_path.is_file():
        raise PackageError(f"{directory} has no {MANIFEST_NAME}")
    manifest = Manifest.parse(manifest_path.read_text(encoding="utf-8"))
    files: dict[str, bytes] = {}
    for table in manifest.tables:
        path = directory / table.file
        if not path.is_file():
            raise PackageError("Package is missing files", [table.file])
        files[table.file] = path.read_bytes()
        read_rows(files[table.file], table)  # fail now rather than after upload
        table.sha256 = hashlib.sha256(files[table.file]).hexdigest()
    return manifest, _zip(manifest, files)


def _zip(manifest: Manifest, files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in {MANIFEST_NAME: manifest.dump().encode("utf-8"), **files}.items():
            info = zipfile.ZipInfo(name, date_time=_ZIP_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content)
    return buffer.getvalue()
