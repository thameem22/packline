from __future__ import annotations

import io
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from packline.errors import ExportError, PackageError, PackageTooLargeError
from packline.packages import FileFormat, PackageArchive, build_package, pack_directory
from tests.conftest import make_table

LIMIT = 10_000_000

MANIFEST = """
format: packline/v1
dataset: network
version: "1"
tables:
  - name: items
    file: items.csv
    columns:
      - {name: id, type: integer}
      - {name: label, type: string}
"""


def make_zip(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def open_items(csv_text: str, manifest: str = MANIFEST) -> list[dict]:
    content = make_zip({"manifest.yaml": manifest, "items.csv": csv_text})
    return PackageArchive.open(content, max_unpacked_bytes=LIMIT).read_tables()["items"].rows


@pytest.mark.parametrize("file_format", list(FileFormat))
def test_every_type_survives_a_round_trip(file_format: FileFormat) -> None:
    table = make_table(
        "everything",
        {
            "s": "string",
            "i": "integer",
            "d": "decimal",
            "b": "boolean",
            "day": "date",
            "at": "timestamp",
        },
        [
            (
                'comma, "quote"\r\nline\rend \u2028',
                -(2**63),
                Decimal("0.10"),
                False,
                date(2026, 1, 2),
                datetime(2026, 1, 2, 3, 4, 5, 678, tzinfo=UTC),
            ),
            ("", 0, Decimal("1E+3"), True, date(1, 1, 1), datetime(1970, 1, 1, tzinfo=UTC)),
            (None, None, None, None, None, None),
        ],
    )
    content = build_package(dataset="network", version="1", tables=[table], file_format=file_format)
    restored = PackageArchive.open(content, max_unpacked_bytes=LIMIT).read_tables()["everything"]
    assert restored.rows == table.rows
    assert restored.schema == table.schema
    assert str(restored.rows[0]["d"]) == "0.10"


def test_csv_export_refuses_text_that_looks_like_null() -> None:
    table = make_table("t", {"s": "string"}, [("\\N",)])
    with pytest.raises(ExportError, match="jsonl"):
        build_package(dataset="network", version="1", tables=[table])


def test_packing_twice_gives_identical_bytes(tmp_path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "manifest.yaml").write_text(MANIFEST, encoding="utf-8")
    (source / "items.csv").write_text("id,label\n1,a\n", encoding="utf-8")
    assert pack_directory(source)[1] == pack_directory(source)[1]


def test_header_may_be_in_any_order() -> None:
    assert open_items("label,id\nx,1\n") == [{"id": 1, "label": "x"}]


@pytest.mark.parametrize(
    ("csv_text", "message"),
    [
        ("", "no header"),
        ("id\n1\n", "missing label"),
        ("id,label,extra\n1,a,b\n", "unexpected extra"),
        ("id,label\n1\n", "line 2: expected 2 values, got 1"),
        ("id,label\n1,a\nx,b\n", "line 3, column id: 'x' is not an integer"),
        ("id,label\n99999999999999999999,a\n", "64-bit"),
    ],
)
def test_bad_csv_is_reported_with_its_location(csv_text: str, message: str) -> None:
    with pytest.raises(PackageError) as error:
        open_items(csv_text)
    assert message in str(error.value)


@pytest.mark.parametrize("path", ["../items.csv", "/items.csv", "a\\items.csv"])
def test_manifest_rejects_paths_outside_the_package(path: str) -> None:
    with pytest.raises(PackageError, match="relative path"):
        open_items("id,label\n", MANIFEST.replace("items.csv", path))


def test_foreign_key_must_reference_a_primary_key() -> None:
    manifest = MANIFEST + (
        "    foreign_keys:\n      - {columns: [id], references: items, referenced_columns: [id]}\n"
    )
    with pytest.raises(PackageError, match="must reference the primary key"):
        open_items("id,label\n", manifest)


def test_checksum_mismatch_is_rejected() -> None:
    manifest = MANIFEST.replace("file: items.csv", f"file: items.csv\n    sha256: {'a' * 64}")
    with pytest.raises(PackageError, match="Checksums"):
        open_items("id,label\n", manifest)


def test_unpacked_size_is_limited() -> None:
    content = make_zip({"manifest.yaml": MANIFEST, "items.csv": "x" * 5000})
    with pytest.raises(PackageTooLargeError):
        PackageArchive.open(content, max_unpacked_bytes=1000)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"not a zip", "not a readable zip"),
        (make_zip({"other.txt": ""}), "no manifest.yaml"),
        (make_zip({"manifest.yaml": MANIFEST}), "missing files"),
        (make_zip({"manifest.yaml": "- just\n- a list\n"}), "not valid"),
        (make_zip({"manifest.yaml": "a: [unclosed"}), "not valid YAML"),
    ],
)
def test_broken_packages_are_rejected(content: bytes, message: str) -> None:
    with pytest.raises(PackageError, match=message):
        PackageArchive.open(content, max_unpacked_bytes=LIMIT)
