#!/usr/bin/env python
"""Run a synthetic LangGraph smoke check locally. No traces leave the process."""

from __future__ import annotations

import asyncio
from typing import TypedDict


class SmokeState(TypedDict):
    input: str
    output: str


async def run_local_smoke() -> SmokeState:
    from langgraph.graph import END, StateGraph
    from langsmith import tracing_context

    def process(state: SmokeState) -> dict[str, str]:
        return {"output": f"Processed: {state['input']}"}

    # Ignore ambient LangChain/LangSmith flags and any inherited trace context.
    with tracing_context(enabled=False, parent=False):
        workflow = StateGraph(SmokeState)
        workflow.add_node("process", process)
        workflow.set_entry_point("process")
        workflow.add_edge("process", END)
        result = await workflow.compile().ainvoke({"input": "Synthetic smoke fixture", "output": ""})
    return SmokeState(input=result["input"], output=result["output"])


def main() -> None:
    result = asyncio.run(run_local_smoke())
    if result["output"] != "Processed: Synthetic smoke fixture":
        raise RuntimeError("Local graph smoke check failed")
    print("Local graph smoke check passed. No remote traces created.")


if __name__ == "__main__":
    main()
