"""Separate B0 N2 gate contract; no provider or real document."""
import sys
import tempfile
from pathlib import Path

import pytest

from apps.api.scripts import journey_v1_n2_export as b0


@pytest.fixture
def external_path():
    with tempfile.TemporaryDirectory(prefix="b0-contract-") as directory:
        yield Path(directory)


@pytest.mark.parametrize("with_output", [False, True])
def test_cli_unexpected_projection_return_still_blocks(monkeypatch, external_path, capsys, with_output):
    target = external_path / "blocked.json"
    args = ["export", "--text", "synthetic"]
    if with_output:
        args += ["--out", str(target)]
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(b0, "export_n2_j1", lambda *args: {"text": "synthetic"})

    def forbidden(*args):
        pytest.fail("unverified CLI reached writer")

    monkeypatch.setattr(b0, "_create_private_output", forbidden)
    assert b0.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert b0.BLOCKED_BY_N2_CONTRACT in captured.err
    assert not target.exists()


@pytest.mark.parametrize("with_output", [False, True])
def test_cli_missing_receipt_blocks(monkeypatch, external_path, capsys, with_output):
    target = external_path / "blocked.json"
    args = ["export", "--text", "synthetic"]
    if with_output:
        args += ["--out", str(target)]
    monkeypatch.setattr(sys, "argv", args)
    assert b0.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert b0.BLOCKED_BY_N2_CONTRACT in captured.err
    assert not target.exists()
