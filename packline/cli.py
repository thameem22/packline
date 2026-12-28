"""Command line tools for building and checking packages."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from packline.config import Settings
from packline.errors import PacklineError
from packline.packages import PackageArchive, pack_directory
from packline.tables import check_integrity


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="packline", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    pack = commands.add_parser("pack", help="build a package from a folder with a manifest.yaml")
    pack.add_argument("directory", type=Path)
    pack.add_argument("-o", "--output", type=Path, help="default: <dataset>-<version>.zip")

    inspect = commands.add_parser("inspect", help="show what a package contains and check its data")
    inspect.add_argument("package", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "pack":
            return _pack(args.directory, args.output)
        return _inspect(args.package)
    except (PacklineError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _pack(directory: Path, output: Path | None) -> int:
    manifest, content = pack_directory(directory)
    output = output or Path(f"{manifest.dataset}-{manifest.version}.zip")
    output.write_bytes(content)
    print(f"wrote {output} ({len(manifest.tables)} tables, {len(content)} bytes)")
    return 0


def _inspect(package: Path) -> int:
    archive = PackageArchive.open(
        package.read_bytes(), max_unpacked_bytes=Settings().max_unpacked_bytes
    )
    tables = archive.read_tables()
    print(f"{archive.manifest.dataset} {archive.manifest.version}")
    for table in tables.values():
        print(f"  {table.name}: {len(table.rows)} rows, {len(table.schema.columns)} columns")
    check_integrity(tables)
    print("data matches the schema")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
