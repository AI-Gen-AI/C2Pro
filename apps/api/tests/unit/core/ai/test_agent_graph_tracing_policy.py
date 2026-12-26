"""Check that the existing graph entry points keep LangSmith export off."""

import ast
from pathlib import Path
from unittest.mock import Mock

import pytest
from langgraph.graph import END, StateGraph
from langsmith import Client, tracing_context
from langsmith.run_trees import RunTree
from typing_extensions import TypedDict

REPO = Path(__file__).resolve().parents[6]
ENTRIES = [
    "scripts/agents/auto_fixer_agent.py",
    "scripts/agents/code_auditor_agent.py",
    "scripts/agents/deployment_orchestrator_agent.py",
    "scripts/agents/qa_swarm/qa_swarm_orchestrator.py",
]
METHODS = {"invoke", "ainvoke", "stream", "astream"}


@pytest.mark.parametrize("entry", ENTRIES)
def test_entry_graph_calls_are_inside_disabled_tracing_context(entry):
    tree = ast.parse((REPO / entry).read_text(encoding="utf-8"))
    guarded = set()
    calls = {
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in METHODS
    }
    for node in ast.walk(tree):
        if not isinstance(node, (ast.With, ast.AsyncWith)):
            continue
        for item in node.items:
            context = item.context_expr
            if not (
                isinstance(context, ast.Call)
                and isinstance(context.func, ast.Name)
                and context.func.id == "tracing_context"
            ):
                continue
            flags = {
                kw.arg: kw.value.value
                for kw in context.keywords
                if isinstance(kw.value, ast.Constant)
            }
            if flags.get("enabled") is False and flags.get("parent") is False:
                guarded.update(child for statement in node.body for child in ast.walk(statement))
    assert calls and calls <= guarded


class SyntheticState(TypedDict):
    text: str


@pytest.mark.asyncio
async def test_sync_and_async_graph_do_not_export_with_ambient_flags(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-local-placeholder")
    exporter = Mock(side_effect=AssertionError("Unexpected trace write"))
    monkeypatch.setattr(Client, "create_run", exporter)
    monkeypatch.setattr(Client, "update_run", exporter)
    monkeypatch.setattr(RunTree, "post", exporter)
    graph = StateGraph(SyntheticState)
    graph.add_node("keep", lambda state: state)
    graph.set_entry_point("keep")
    graph.add_edge("keep", END)
    app = graph.compile()
    fixture = {"text": "synthetic fixture"}
    with tracing_context(enabled=False, parent=False):
        assert app.invoke(fixture) == fixture
        assert await app.ainvoke(fixture) == fixture
    exporter.assert_not_called()
