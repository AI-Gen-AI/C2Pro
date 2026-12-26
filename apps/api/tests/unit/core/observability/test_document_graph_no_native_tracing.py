"""Documentary graph state does not start SDK traces, even under explicit opt-in."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from langgraph.graph import END, START, StateGraph
from langsmith import Client, tracing_context
from langsmith.run_helpers import get_current_run_tree
from langsmith.utils import tracing_is_enabled

from src.core.tasks import project_graph_tasks


@pytest.fixture
def isolate_langsmith_and_langchain_sdks():
    # Override the suite-wide SDK stub only here; tracing uses an explicit offline client.
    return None


@pytest.mark.asyncio
async def test_project_worker_runs_real_graph_without_raw_langsmith_trace(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    sender = Mock()
    client = Mock(spec=Client)
    client.create_run = sender
    seen = []

    def consume(state):
        assert tracing_is_enabled() is False
        assert get_current_run_tree() is None
        seen.extend(state["structured_document_quotes"])
        return state

    workflow = StateGraph(dict)
    workflow.add_node("consume", consume)
    workflow.add_edge(START, "consume")
    workflow.add_edge("consume", END)
    monkeypatch.setattr(project_graph_tasks, "build_project_graph", workflow.compile)
    repo = SimpleNamespace(list_trusted_for_project=AsyncMock(return_value=[]))
    quotes = [{"quote": "documentary-quote-canary"}]
    with tracing_context(enabled=True, parent=False, client=client):
        assert tracing_is_enabled() is True
        await project_graph_tasks.run_project_graph_once(
            project_id=uuid4(), tenant_id=uuid4(), artifact_repository=repo,
            structured_document_quotes=quotes,
        )
    assert seen == quotes
    sender.assert_not_called()
    client.update_run.assert_not_called()


def test_coherence_stream_disables_tracing_only_during_graph_work(monkeypatch):
    from importlib import import_module

    coherence_graph = import_module("src.coherence.graph.graph")
    client = Mock(spec=Client)
    closed = []

    def stream(_state):
        try:
            assert tracing_is_enabled() is False
            yield {"node": "document-output-canary"}
        finally:
            assert tracing_is_enabled() is False
            closed.append(True)

    monkeypatch.setattr(coherence_graph, "get_coherence_subgraph", lambda: SimpleNamespace(stream=stream))
    with tracing_context(enabled=True, parent=False, client=client):
        results = coherence_graph.evaluate_coherence_with_streaming([])
        assert next(results) == ("node", "document-output-canary")
        assert tracing_is_enabled() is True
        results.close()
        assert tracing_is_enabled() is True
    assert closed == [True]
    client.create_run.assert_not_called()
