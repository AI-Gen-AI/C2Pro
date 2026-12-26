"""Verify a real synthetic LangGraph invocation performs no remote export."""

import os
from pathlib import Path
from unittest.mock import Mock

import pytest
from langsmith import Client
from langsmith.run_trees import RunTree

from scripts.generate_langsmith_traces import main


def test_local_graph_with_ambient_and_dotenv_tracing(monkeypatch, capsys, tmp_path: Path):
    for flag in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
        monkeypatch.setenv(flag, "true")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("LANGSMITH_API_KEY=test-placeholder-not-for-network\n")
    create = Mock(side_effect=AssertionError("Unexpected SDK write"))
    monkeypatch.setattr(Client, "create_run", create)
    monkeypatch.setattr(Client, "update_run", create)
    monkeypatch.setattr(RunTree, "post", create)
    assert "LANGSMITH_API_KEY" not in os.environ
    main()
    assert "LANGSMITH_API_KEY" not in os.environ
    create.assert_not_called()
    assert "Local graph smoke check passed" in capsys.readouterr().out


@pytest.mark.parametrize("flag", ["LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"])
def test_local_graph_does_not_export_despite_ambient_key(monkeypatch, flag):
    monkeypatch.setenv(flag, "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-local-placeholder")
    export = Mock(side_effect=AssertionError("Unexpected SDK write"))
    monkeypatch.setattr(Client, "create_run", export)
    monkeypatch.setattr(Client, "update_run", export)
    monkeypatch.setattr(RunTree, "post", export)
    main()
    export.assert_not_called()
