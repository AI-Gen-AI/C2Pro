"""
graph.py — LangGraph Subgraph Builder for Coherence Engine v0.3

Builds and compiles the coherence evaluation subgraph with the following topology:

    prepare_context → [deterministic, llm] (parallel) → cross_clause → scoring → format

The subgraph can be:
1. Invoked standalone for coherence evaluation
2. Composed into a larger LangGraph pipeline
3. Used with checkpointing for resumable evaluation

Location: apps/api/src/coherence/graph/graph.py
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langsmith import tracing_context

from src.coherence.application.services.category_router import (
    CategoryRouter,
    ChunkSignal,
)
from src.coherence.category_registry import CanonicalCategory
from src.coherence.domain.segments import Segment, SegmentSource, SegmentType
from src.coherence.domain.v2_constants import SCORE_VERSION_V1

from ..models import Clause, EnrichedCoherenceResult, FindingSignal
from .nodes import (
    cross_clause_eval,
    deterministic_evaluate,
    format_output,
    llm_semantic_evaluate_async,
    prepare_context_async,
    rag_similarity_check_async,
    scoring_arbiter,
)
from .state import CoherenceGraphState, EvaluationConfig, split_evidence

CoherenceStateGraph = StateGraph[CoherenceGraphState, None, CoherenceGraphState, CoherenceGraphState]

logger = logging.getLogger(__name__)


_DB_DOC_TYPE_TO_REGISTRY: dict[str, str] = {
    "contract": "contract",
    "budget": "budget_boq",
    "budget_boq": "budget_boq",
    "schedule": "schedule_gantt",
    "schedule_gantt": "schedule_gantt",
    "technical": "technical_spec",
    "technical_spec": "technical_spec",
}

_ROUTER_TO_COHERENCE_CATEGORY: dict[CanonicalCategory, str] = {
    CanonicalCategory.LEGAL: "LEGAL",
    CanonicalCategory.SCOPE: "SCOPE",
    CanonicalCategory.BUDGET: "BUDGET",
    CanonicalCategory.SCHEDULE: "TIME",
    CanonicalCategory.TECHNICAL: "TECHNICAL",
    CanonicalCategory.QUALITY: "QUALITY",
}


def _honest_null_result(final_state: dict[str, Any]) -> EnrichedCoherenceResult:
    diagnostics = final_state.get("diagnostics") or {}
    reason = diagnostics.get("reason") or "coherence_result_missing"
    return EnrichedCoherenceResult(
        overall_score=None,
        alerts=[],
        calculated_at=datetime.now(UTC),
        score_version=SCORE_VERSION_V1,
        score_reason=reason,
        score_missing_dimensions=diagnostics.get("missing_dimensions"),
        finding_signals=[],
        evidence_limitations=dict(final_state.get("evidence_limitations") or {}),
    )


# =============================================================================
# GRAPH BUILDER
# =============================================================================


def build_coherence_subgraph() -> CoherenceStateGraph:
    """
    Build the coherence evaluation subgraph.

    Graph topology (Phase 6 - with RAG):
        START → prepare_context → deterministic_evaluate → llm_semantic_evaluate
              → rag_similarity_check → cross_clause_eval → scoring_arbiter
              → format_output → END

    Note: In future iterations, deterministic, LLM, and RAG can run
    in parallel using LangGraph's fan-out/fan-in pattern. For v0.3 Phase 6,
    we run them sequentially with LLM/RAG skipped in low_budget_mode.

    Returns:
        StateGraph: Uncompiled graph ready for compilation or composition
    """
    # Create graph with state schema
    graph = StateGraph(CoherenceGraphState)

    # Add nodes
    graph.add_node("prepare_context", prepare_context_async)
    graph.add_node("deterministic_evaluate", deterministic_evaluate)
    graph.add_node("llm_semantic_evaluate", llm_semantic_evaluate_async)
    graph.add_node("rag_similarity_check", rag_similarity_check_async)
    graph.add_node("cross_clause_eval", cross_clause_eval)
    graph.add_node("scoring_arbiter", scoring_arbiter)
    graph.add_node("format_output", format_output)

    # Define edges (sequential flow for v0.3)
    # START → prepare_context
    graph.set_entry_point("prepare_context")

    # prepare_context → deterministic_evaluate
    graph.add_edge("prepare_context", "deterministic_evaluate")

    # deterministic_evaluate → llm_semantic_evaluate
    graph.add_edge("deterministic_evaluate", "llm_semantic_evaluate")

    # llm_semantic_evaluate → rag_similarity_check
    graph.add_edge("llm_semantic_evaluate", "rag_similarity_check")

    # rag_similarity_check → cross_clause_eval
    graph.add_edge("rag_similarity_check", "cross_clause_eval")

    # cross_clause_eval → scoring_arbiter
    graph.add_edge("cross_clause_eval", "scoring_arbiter")

    # scoring_arbiter → format_output
    graph.add_edge("scoring_arbiter", "format_output")

    # format_output → END
    graph.add_edge("format_output", END)

    logger.info("Coherence subgraph (with RAG) built successfully")

    return graph


def build_parallel_coherence_subgraph() -> CoherenceStateGraph:
    """
    Build coherence subgraph with parallel evaluation (future enhancement).

    Graph topology (Phase 6 - with RAG):
        START → prepare_context → [det, llm, rag] (parallel) → fan_in
              → cross_clause → scoring → format → END

    This version uses LangGraph's conditional branching to run
    deterministic, LLM, and RAG evaluation in parallel, then fan-in.

    Returns:
        StateGraph: Uncompiled graph with parallel evaluation
    """
    graph = StateGraph(CoherenceGraphState)

    # Add nodes
    graph.add_node("prepare_context", prepare_context_async)
    graph.add_node("deterministic_evaluate", deterministic_evaluate)
    graph.add_node("llm_semantic_evaluate", llm_semantic_evaluate_async)
    graph.add_node("rag_similarity_check", rag_similarity_check_async)
    graph.add_node("fan_in", _fan_in_node)  # Synchronization point
    graph.add_node("cross_clause_eval", cross_clause_eval)
    graph.add_node("scoring_arbiter", scoring_arbiter)
    graph.add_node("format_output", format_output)

    # Entry point
    graph.set_entry_point("prepare_context")

    # Fan-out: prepare_context → all three evaluators
    graph.add_edge("prepare_context", "deterministic_evaluate")
    graph.add_edge("prepare_context", "llm_semantic_evaluate")
    graph.add_edge("prepare_context", "rag_similarity_check")

    # Fan-in: all evaluators → fan_in
    graph.add_edge("deterministic_evaluate", "fan_in")
    graph.add_edge("llm_semantic_evaluate", "fan_in")
    graph.add_edge("rag_similarity_check", "fan_in")

    # Continue sequential
    graph.add_edge("fan_in", "cross_clause_eval")
    graph.add_edge("cross_clause_eval", "scoring_arbiter")
    graph.add_edge("scoring_arbiter", "format_output")
    graph.add_edge("format_output", END)

    logger.info("Parallel coherence subgraph (with RAG) built successfully")

    return graph


def _fan_in_node(state: CoherenceGraphState) -> dict[str, Any]:
    """
    Fan-in synchronization node for parallel evaluation.

    This node doesn't do any work; it just serves as a synchronization
    point where the graph waits for deterministic, LLM, and RAG
    evaluation to complete before proceeding.
    """
    logger.info(
        f"fan_in: {len(state.deterministic_signals)} det signals, "
        f"{len(state.llm_signals)} llm signals, "
        f"{len(state.cross_pairs)} RAG pairs"
    )
    return {}  # No state changes, just synchronization


def _seed_coverage_from_category_router(clauses: list[Clause]) -> dict[str, bool]:
    """TS-IA-COH-ROUTING-001 — Convert router relevance into coherence coverage.

    Routing is intentionally separate from scoring: this helper only marks
    categories as assessed. It does not create FindingSignal objects. The
    `SCHEDULE -> TIME` boundary mapping is explicit here because the registry
    uses SCHEDULE while the current coherence scoring enum uses TIME.
    """
    if not clauses:
        return {}

    try:
        router = CategoryRouter.from_registry()
    except Exception as exc:  # noqa: BLE001 — routing must fail open
        logger.warning("category_router_unavailable: %s", exc)
        return {}

    coverage: dict[str, bool] = {}
    for clause in clauses:
        doc_type = str(clause.data.get("document_type") or "other")
        segment_type = _segment_type_for_doc_type(doc_type)
        segment = Segment(
            segment_type=segment_type,
            ordinal=0,
            source=SegmentSource.FILE,
            start_offset=0,
            end_offset=len(clause.text),
        )
        # BCK-064: normalize domain doc_type → registry prior key before routing.
        registry_doc_type = _DB_DOC_TYPE_TO_REGISTRY.get(doc_type, doc_type)
        result = router.route(
            chunks=[
                ChunkSignal(
                    chunk_id=clause.id,
                    text=clause.text,
                )
            ],
            doc_type=registry_doc_type,
            segments=[segment],
        )
        for category in result.relevant_categories():
            mapped = _ROUTER_TO_COHERENCE_CATEGORY[category]
            coverage[mapped] = True

    return coverage


def _segment_type_for_doc_type(doc_type: str) -> SegmentType:
    """Map document type labels into the routing segment enum."""
    normalized = doc_type.strip().lower()
    if normalized == "contract":
        return SegmentType.LEGAL
    if normalized == "budget_boq" or normalized == "budget":
        return SegmentType.BUDGET
    if normalized == "schedule_gantt" or normalized == "schedule":
        return SegmentType.SCHEDULE
    if normalized == "technical_spec" or normalized == "technical":
        return SegmentType.TECHNICAL
    if normalized == "quality":
        return SegmentType.QUALITY
    if normalized == "scope":
        return SegmentType.SCOPE
    return SegmentType.MIXED


# =============================================================================
# COMPILED SUBGRAPH
# =============================================================================


# Compile the default subgraph
_compiled_graph: CompiledStateGraph[CoherenceGraphState, None, CoherenceGraphState, CoherenceGraphState] | None = None


def get_coherence_subgraph() -> CompiledStateGraph[CoherenceGraphState, None, CoherenceGraphState, CoherenceGraphState]:
    """
    Get the compiled coherence subgraph (lazy initialization).

    Returns:
        CompiledGraph: Ready-to-invoke coherence evaluation graph
    """
    global _compiled_graph
    if _compiled_graph is None:
        graph = build_coherence_subgraph()
        _compiled_graph = graph.compile()
        logger.info("Coherence subgraph compiled")
    return _compiled_graph


# Export the compiled subgraph for direct use
coherence_subgraph = None  # Lazy-loaded via get_coherence_subgraph()


# =============================================================================
# CONVENIENCE FUNCTIONS
# =============================================================================


def evaluate_coherence(
    clauses: list[Clause],
    project_id: str = "default",
    config: EvaluationConfig | None = None,
) -> EnrichedCoherenceResult:
    """
    Evaluate coherence for a list of clauses.

    This is the main entry point for coherence evaluation. It:
    1. Creates initial state from input clauses
    2. Runs the coherence subgraph
    3. Returns the enriched result

    Args:
        clauses: List of Clause objects to evaluate
        project_id: Optional project identifier
        config: Optional evaluation configuration

    Returns:
        EnrichedCoherenceResult with score, alerts, and diagnostics

    Example:
        >>> from coherence.models import Clause
        >>> clauses = [
        ...     Clause(id="bud-1", text="Budget: $100,000", data={"planned": 100000, "current": 120000}),
        ...     Clause(id="sch-1", text="Deadline: 2024-06-01", data={"end_date": "2024-06-01"}),
        ... ]
        >>> result = evaluate_coherence(clauses)
        >>> print(f"Score: {result.overall_score}")
    """
    clauses, limitations = split_evidence(clauses)
    router_coverage = _seed_coverage_from_category_router(clauses)

    # Create initial state
    initial_state = CoherenceGraphState(
        project_id=project_id,
        clauses=clauses,
        config=config or EvaluationConfig(),
        coverage_map=router_coverage,
        evidence_limitations=limitations,
    )

    graph = get_coherence_subgraph()

    async def _invoke_async() -> dict[str, Any]:
        with tracing_context(enabled=False, parent=False):
            return await graph.ainvoke(initial_state)

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        final_state = asyncio.run(_invoke_async())
    else:
        raise RuntimeError(
            "evaluate_coherence cannot run inside an active event loop; "
            "use evaluate_coherence_async instead."
        )

    # Extract result
    result = final_state.get("result")
    if result is None:
        result = _honest_null_result(final_state)

    return result


async def evaluate_coherence_async(
    clauses: list[Clause],
    project_id: str = "default",
    config: EvaluationConfig | None = None,
    seed_signals: list[FindingSignal] | None = None,
    seed_coverage: dict[str, bool] | None = None,
) -> EnrichedCoherenceResult:
    """
    Async version of evaluate_coherence.

    Uses LangGraph's async invocation for better performance in
    async contexts (e.g., FastAPI endpoints).

    Args:
        clauses: List of Clause objects to evaluate
        project_id: Optional project identifier
        config: Optional evaluation configuration
        seed_signals: Optional list of pre-built FindingSignals to inject
            as deterministic_signals before evaluation (used by the
            risk→signal bridge for LLM-extracted risks).
        seed_coverage: Optional coverage map seed to pre-mark categories
            as assessed before evaluation (used by the risk→signal bridge).

    Returns:
        EnrichedCoherenceResult with score, alerts, and diagnostics
    """
    clauses, limitations = split_evidence(clauses)
    router_coverage = _seed_coverage_from_category_router(clauses)
    coverage_seed = dict(router_coverage)
    if seed_coverage:
        for category, assessed in seed_coverage.items():
            coverage_seed[category] = coverage_seed.get(category, False) or assessed

    # Create initial state
    initial_state = CoherenceGraphState(
        project_id=project_id,
        clauses=clauses,
        config=config or EvaluationConfig(),
        deterministic_signals=seed_signals or [],
        coverage_map=coverage_seed,
        evidence_limitations=limitations,
    )

    # Get compiled graph
    graph = get_coherence_subgraph()

    # Run evaluation asynchronously
    with tracing_context(enabled=False, parent=False):
        final_state = await graph.ainvoke(initial_state)

    # Extract result
    result = final_state.get("result")
    if result is None:
        result = _honest_null_result(final_state)

    return result


def evaluate_coherence_with_streaming(
    clauses: list[Clause],
    project_id: str = "default",
    config: EvaluationConfig | None = None,
) -> Iterator[tuple[str, Any]]:
    """
    Evaluate coherence with streaming updates.

    Yields intermediate states as each node completes, useful for
    progress tracking in UI.

    Args:
        clauses: List of Clause objects to evaluate
        project_id: Optional project identifier
        config: Optional evaluation configuration

    Yields:
        Tuple of (node_name, partial_state) as each node completes
    """
    clauses, limitations = split_evidence(clauses)
    initial_state = CoherenceGraphState(
        project_id=project_id,
        clauses=clauses,
        config=config or EvaluationConfig(),
        evidence_limitations=limitations,
    )

    graph = get_coherence_subgraph()

    with tracing_context(enabled=False, parent=False):
        stream = iter(graph.stream(initial_state))
    try:
        while True:
            with tracing_context(enabled=False, parent=False):
                output = next(stream, None)
            if output is None:
                return
            # Do not leave the caller in the disabled tracing context while it consumes an item.
            yield from output.items()
    finally:
        close_stream = getattr(stream, "close", None)
        if callable(close_stream):
            with tracing_context(enabled=False, parent=False):
                close_stream()


# =============================================================================
# EXPORTS
# =============================================================================

__all__ = [
    "build_coherence_subgraph",
    "build_parallel_coherence_subgraph",
    "get_coherence_subgraph",
    "coherence_subgraph",
    "evaluate_coherence",
    "evaluate_coherence_async",
    "evaluate_coherence_with_streaming",
]
