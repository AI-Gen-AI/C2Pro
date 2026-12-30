"""Verify dry runs do not construct or call an SDK, even with ambient opt-in."""

import importlib.util
from pathlib import Path
from unittest.mock import Mock

import langsmith
import pytest

SCRIPT = (
    Path(__file__).resolve().parents[6] / "infrastructure/scripts/langsmith_dataset_manager.py"
)
spec = importlib.util.spec_from_file_location("dataset_manager_policy", SCRIPT)
manager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manager)


@pytest.fixture
def sdk(monkeypatch):
    for flag in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
        monkeypatch.setenv(flag, "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-local-placeholder")
    client = Mock()
    monkeypatch.setattr(langsmith, "Client", client)
    return client


@pytest.mark.parametrize(
    "args",
    [
        ["upload", "--service", "coherence", "--path", "file-not-read.json"],
        ["sync-metrics", "--dataset", "synthetic-example"],
        ["create-run", "--dataset", "synthetic-example", "--model", "test"],
    ],
)
def test_planning_is_local(args, sdk):
    assert manager.main(args) == 0
    sdk.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [["list"], ["download", "--dataset", "synthetic-example", "--output", "not-written.json"]],
)
def test_remote_reads_require_explicit_opt_in(args, sdk):
    with pytest.raises(SystemExit, match="2"):
        manager.main(args)
    sdk.assert_not_called()


def test_explicit_list_uses_only_read_method(sdk):
    sdk.return_value.list_datasets.return_value = []
    assert manager.main(["list", "--remote-read"]) == 0
    assert [call[0] for call in sdk.return_value.method_calls] == ["list_datasets"]
