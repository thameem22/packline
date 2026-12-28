from __future__ import annotations

from pathlib import Path

import pytest

from packline.cli import main
from tests.conftest import make_package, make_table


def write_folder(directory: Path) -> None:
    directory.mkdir()
    (directory / "manifest.yaml").write_text(
        "\n".join(
            [
                "format: packline/v1",
                "dataset: network",
                'version: "1"',
                "tables:",
                "  - name: stations",
                "    file: stations.csv",
                "    primary_key: [station_id]",
                "    columns:",
                "      - {name: station_id, type: integer}",
                "      - {name: zone, type: string}",
            ]
        ),
        encoding="utf-8",
    )
    (directory / "stations.csv").write_text("station_id,zone\n1,north\n1,north\n", encoding="utf-8")


def test_pack_writes_a_package(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    source = tmp_path / "source"
    write_folder(source)
    output = tmp_path / "network.zip"
    assert main(["pack", str(source), "-o", str(output)]) == 0
    assert "1 tables" in capsys.readouterr().out
    assert main(["inspect", str(output)]) == 1
    captured = capsys.readouterr()
    assert "stations: 2 rows, 2 columns" in captured.out
    assert "stations has 1 duplicate" in captured.err


def test_inspect_accepts_clean_data(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    package = tmp_path / "ok.zip"
    package.write_bytes(make_package(make_table("t", {"a": "string"}, [("x",)])))
    assert main(["inspect", str(package)]) == 0
    assert "data matches the schema" in capsys.readouterr().out


def test_errors_are_reported(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    assert main(["pack", str(tmp_path)]) == 1
    assert main(["inspect", str(tmp_path / "nope.zip")]) == 1
    assert capsys.readouterr().err.count("error:") == 2
