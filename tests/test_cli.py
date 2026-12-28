from __future__ import annotations

from pathlib import Path

import pytest

from packline.cli import main
from tests.conftest import RETAIL, make_package, make_table


def test_pack_writes_a_package(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    output = tmp_path / "retail.zip"
    assert main(["pack", str(RETAIL), "-o", str(output)]) == 0
    assert "4 tables" in capsys.readouterr().out
    # The example ships with a duplicate customer for the pipeline to clean up.
    assert main(["inspect", str(output)]) == 1
    captured = capsys.readouterr()
    assert "order_lines: 4 rows, 5 columns" in captured.out
    assert "customers has 1 duplicate" in captured.err


def test_inspect_accepts_clean_data(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    package = tmp_path / "ok.zip"
    package.write_bytes(make_package(make_table("t", {"a": "string"}, [("x",)])))
    assert main(["inspect", str(package)]) == 0
    assert "data matches the schema" in capsys.readouterr().out


def test_errors_are_reported(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    assert main(["pack", str(tmp_path)]) == 1
    assert main(["inspect", str(tmp_path / "nope.zip")]) == 1
    assert capsys.readouterr().err.count("error:") == 2
