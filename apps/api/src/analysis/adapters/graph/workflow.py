from __future__ import annotations

import asyncio
import os
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

import structlog
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, StateGraph
from langgraph.graph._node import StateNode
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer
from langsmith import tracing_context

from src.analysis.adapters.graph.nodes import (
    budget_parser_node,
    critique_node,
    human_interrupt_node,
    risk_extractor_node,
    route_after_human_interrupt,
    router_node,
    save_to_db_node,
    wbs_extractor_node,
)
from src.analysis.adapters.graph.nodes_extended import (
    citation_validator_node,
    coherence_scorer_node,
    decision_intelligence_node,
    document_ingestion_node,
    final_assembler_node,
    knowledge_graph_builder_node,
    pii_anonymizer_node,
    raci_generator_node,
    stakeholder_extractor_node,
)
from src.analysis.adapters.graph.schema import ProjectState
from src.analysis.domain.critique_evaluation import CritiqueEvaluationService
from src.analysis.domain.node_result import NodeResult, NodeStatus

if TYPE_CHECKING:
    from psycopg import AsyncConnection
    from psycopg_pool import AsyncConnectionPool

logger = structlog.get_logger()

ProjectWorkflow = StateGraph[ProjectState, None, ProjectState, ProjectState]
ProjectGraph = CompiledStateGraph[ProjectState, None, ProjectState, ProjectState]


class AsyncPostgresSaverFactory(Protocol):
    """Factory protocol shared by the legacy and current checkpoint imports."""

    def __call__(
        self,
        *,
        conn: AsyncConnectionPool[AsyncConnection[dict[str, Any]]],
    ) -> BaseCheckpointSaver[str]: ...


_graph_app: ProjectGraph | None = None

# Stateless routing service — reused across all conditional-edge evaluations.
_critique_evaluator = CritiqueEvaluationService()


# Do not enter N12/HITL with a FAILED N4 provider. An empty successful
# extraction (NO_FINDINGS_UNASSESSED) is different: it remains reviewable.
def route_after_risk_extraction(state: ProjectState) -> Literal["terminated", "critique", "selective_review"]:
    from src.analysis.domain.selective_review import applies

    if state.get("workflow_terminated") is True:
        return "terminated"
    return "selective_review" if applies(state) else "critique"


async def selective_review_node(state: ProjectState) -> ProjectState:
    """ADR-034: completed N4 is a proposal, not a whole-graph trust decision."""
    from src.analysis.application.selective_review import persist_provisional_run

    try:
        update = await persist_provisional_run(state)
    except Exception as exc:
        # Contract/provider/database exception messages must not reach logs.
        raise RuntimeError(f"selective review persistence failed: {type(exc).__name__}") from None
    return cast(ProjectState, update)


# ── Conditional edge: route after critique ──────────────────────────────────
#
# Returns the *logical* routing decision string. The physical destination may
# be remapped in the conditional path_map (see ``build_workflow``):
# ``"stakeholder_extractor"`` is remapped to ``"enrichment_dispatch"``, the
# fan-out node that launches the parallel enrichment branches. The Literal
# return type is preserved verbatim so unit tests in
# ``tests/analysis/adapters/graph/test_workflow_routing_swarm.py`` (which
# assert these exact strings) keep working unchanged.

def _next_after_critique_v2(state: ProjectState) -> Literal[
    "risk_extractor",
    "wbs_extractor",
    "budget_parser",
    "human_interrupt",
    "stakeholder_extractor",
]:
    """Thin conditional edge — delegates branching to CritiqueEvaluationService.

    Two escape hatches let operators force the flow past the HITL gate so
    that downstream nodes (N8 coherence_scorer with the risk→signal bridge,
    N17 save_to_db) actually run even when the LLM extraction quality is
    low and critique would normally pause for human review:

    * ``C2PRO_AI_MOCK=1`` — historical mock-mode flag (kept for tests).
    * ``C2PRO_SKIP_HITL=1`` — independent operator override. Lets you
      use a real LLM but skip the HITL pause so coherence/persistence
      still complete. ``human_approval_required`` remains in state for
      visibility, but the workflow routes through enrichment_dispatch.
    """
    return cast(
        Literal[
            "risk_extractor",
            "wbs_extractor",
            "budget_parser",
            "human_interrupt",
            "stakeholder_extractor",
        ],
        _critique_evaluator.determine_next_step(
            human_approval_required=bool(state.get("human_approval_required")),
            critique_notes=state.get("critique_notes", "") or "",
            retry_count=int(state.get("retry_count", 0)),
            doc_type=state.get("doc_type") or "",
            # UNKNOWN/N12 is fail-closed even in mock/test mode. A
            # synthetic extraction must never route around a required
            # human decision and leave a terminal, non-resumable checkpoint.
            skip_hitl=(
                _skip_hitl_requested()
                and not bool(state.get("human_approval_required"))
            ),
        ),
    )


def _skip_hitl_requested() -> bool:
    """Whether an operator override routes this run past the HITL gate.

    Lane C / C3b-1: a skipped gate leaves a PROPOSED candidate with no
    resumable interrupt, i.e. one no canonical approval can reach. Settings
    refuse to start in production with either flag; this re-checks at the
    routing point so a mis-set environment variable can never take effect
    there (fail closed: the run pauses for a real human decision).
    """
    # An explicit zero opts this lane out of the legacy AI-mock shortcut;
    # provider mocking remains enabled without bypassing the review gate.
    override = os.getenv("C2PRO_SKIP_HITL")
    requested = (override == "1") if override is not None else (os.getenv("C2PRO_AI_MOCK", "0") == "1")
    if requested and os.getenv("ENVIRONMENT", "").strip().lower() == "production":
        logger.error("hitl_skip_refused_in_production")
        return False
    return requested


# ── Enrichment fan-out point (passthrough) ──────────────────────────────────


def enrichment_dispatch_node(_state: ProjectState) -> dict[str, Any]:
    """TS-UA-ANA-GRAPH-001 - Anchor the fan-out without rewriting shared state.

    Synchronous on purpose: the node emits a constant empty patch and performs
    no I/O, so it needs no event-loop hop. LangGraph registers sync and async
    nodes identically (``add_node`` wraps either), and the empty-patch return
    is the sole contract downstream branches depend on.

    Why this node exists:
        1. The critique conditional edge must terminate at a *single* physical
           target (LangGraph conditional ``path_map`` values are 1:1, not 1:N).
           Routing the logical decision ``"stakeholder_extractor"`` to this
           dispatch keeps the routing service contract unchanged.
        2. ``human_interrupt`` (N13/14) rejoins the same dispatch so both the
           HITL and non-HITL paths feed a unified parallel cut.
        3. With three unconditional outgoing edges, LangGraph launches N6, N8,
           and N15 concurrently — this is the canonical static-parallelism
           idiom and avoids the ``Send`` API (which would fork state in ways
           that complicate the N10 fan-in merge).

    State semantics:
        Emits an empty patch. The incoming state already exists in the graph;
        rewriting the full state immediately before a parallel cut can cause
        identity keys such as ``project_id`` to be observed as concurrent
        writes by LangGraph.
    """
    return {}


def unclassified_document_node(_state: ProjectState) -> dict[str, Any]:
    """Stop when N3 has no reliable type; do not guess an extractor by keywords.

    The caller may retry classification after a provider recovery or review,
    but this run cannot be recorded as an analyzed/approved document.
    """
    return {
        "workflow_terminated": True,
        "termination_reason": "classification_unassessed",
        "human_approval_required": False,
        "confidence_score": None,
        "extracted_risks": [],
        "extracted_wbs": [],
        "node_results": [
            NodeResult(
                node="unclassified_document",
                status=NodeStatus.DEGRADED,
                degradation_reason="classification_unassessed",
            )
        ],
    }


def unextractable_document_node(_state: ProjectState) -> dict[str, Any]:
    """End an unreadable document without fabricated AI findings or approval.

    N1 and N3 have already recorded the missing extractable text. This is a
    blocked/precondition-failed path: it must not call an extractor, N12, or
    HITL without evidence, nor silently count as a completed analysis.
    The document processing layer remains responsible for OCR/retry status.
    """
    return {
        "workflow_terminated": True,
        "termination_reason": "insufficient_extractable_text",
        "human_approval_required": False,
        "confidence_score": None,
        "extracted_risks": [],
        "extracted_wbs": [],
        "node_results": [
            NodeResult(
                node="unextractable_document",
                status=NodeStatus.SKIPPED,
                degradation_reason="insufficient_extractable_text",
            )
        ],
    }


# ── Graph builder ────────────────────────────────────────────────────────────


def build_workflow() -> ProjectWorkflow:
    """Build the full N1–N17 orchestration graph with parallel enrichment.

    Topology::

        N1 (document_ingestion)
         │
        N2 (pii_anonymizer)
         │
        N3 (router) ──► [N4 risk | N5 wbs | N9 budget]
                              │
                         N12 (critique)
                              │
              ┌───────────────┼─────────────────────────┐
              ▼               ▼                         ▼
         (retry N4/5/9)  N13/14 (HITL)         enrichment_dispatch
                              │                         ▲
                              └─────────────────────────┘
                                                        │
                              ┌─────────────────────────┼─────────────────────────┐
                              ▼                         ▼                         ▼
                       N6 (stakeholder)         N8 (coherence)           N15 (citation)
                              │
                       N7 (raci)
                              │                         │                         │
                              └────────────► N10 (knowledge_graph) ◄──────────────┘
                                                        │   (fan-in barrier)
                                              N11 (decision_intelligence)
                                                        │
                                                  N17 (save_to_db)
                                                        │
                                                  N16 (final_assembler)
                                                        │
                                                       END

    Parallel-write state-safety contract (see ``ProjectState``):

        Branch A:  N6 → ``extracted_stakeholders``
                   N7 → ``raci_matrix``
        Branch B:  N8 → ``coherence_score``, ``coherence_breakdown``,
                        ``coherence_reason``, ``coherence_missing_dimensions``
        Branch C:  N15 → ``citations``, ``citation_validation_passed``

        Every branch writes a *disjoint* set of state keys, so LangGraph's
        default last-write-wins merge is correct for them — **no additional
        reducers required**. The only shared key is ``messages``, whose
        schema already declares ``Annotated[list[BaseMessage], add_messages]``.
        ``add_messages`` performs id-based deduplicated append, which is
        exactly the merge semantic needed at the N10 fan-in barrier.

    Routing contract preserved:

        ``CritiqueEvaluationService.determine_next_step`` still returns the
        literal string ``"stakeholder_extractor"`` (asserted by
        ``test_workflow_routing_swarm.py``). The conditional ``path_map``
        below remaps that *logical* destination to the *physical* dispatch
        node. Tests are not affected.
    """
    workflow: ProjectWorkflow = StateGraph(ProjectState)

    # ── Node registration ────────────────────────────────────────────────
    # Pre-processing
    workflow.add_node("document_ingestion", document_ingestion_node)        # N1
    workflow.add_node("pii_anonymizer", pii_anonymizer_node)                # N2

    # Classification & extraction
    workflow.add_node("router", router_node)                                # N3
    workflow.add_node("unextractable_document", cast(StateNode[ProjectState, None], unextractable_document_node))
    workflow.add_node("unclassified_document", cast(StateNode[ProjectState, None], unclassified_document_node))
    workflow.add_node("risk_extractor", risk_extractor_node)                # N4
    workflow.add_node("selective_review", selective_review_node)             # ADR-034
    workflow.add_node("wbs_extractor", wbs_extractor_node)                  # N5
    workflow.add_node("budget_parser", budget_parser_node)                  # N9

    # QA & HITL
    workflow.add_node("critique", critique_node)                            # N12
    workflow.add_node("human_interrupt", human_interrupt_node)              # N13/N14

    # Parallel-enrichment fan-out point (passthrough — no business logic)
    workflow.add_node(
        "enrichment_dispatch",
        cast(StateNode[ProjectState, None], enrichment_dispatch_node),
    )

    # Enrichment branches (run concurrently after dispatch)
    workflow.add_node("stakeholder_extractor", stakeholder_extractor_node)  # N6
    workflow.add_node("raci_generator", raci_generator_node)                # N7
    workflow.add_node("coherence_scorer", coherence_scorer_node)            # N8
    workflow.add_node("citation_validator", citation_validator_node)        # N15

    # Synthesis & persistence
    workflow.add_node("knowledge_graph", knowledge_graph_builder_node)      # N10 (fan-in)
    workflow.add_node("save_to_db", save_to_db_node)                        # N17

    # Assembly
    workflow.add_node("decision_intelligence", decision_intelligence_node)  # N11
    workflow.add_node("final_assembler", final_assembler_node)              # N16

    # ── Entry ────────────────────────────────────────────────────────────
    workflow.set_entry_point("document_ingestion")

    # ── Pre-processing chain: N1 → N2 → N3 ──────────────────────────────
    workflow.add_edge("document_ingestion", "pii_anonymizer")
    workflow.add_edge("pii_anonymizer", "router")

    # ── Router (N3) → extraction branch ─────────────────────────────────
    workflow.add_conditional_edges(
        "router",
        lambda state: state["doc_type"],
        {
            "contract": "risk_extractor",
            "technical_spec": "wbs_extractor",
            "budget": "budget_parser",
            "schedule": "wbs_extractor",
            "specification": "wbs_extractor",
            "drawing": "wbs_extractor",
            "other": "risk_extractor",
            "insufficient_extractable_text": "unextractable_document",
            "classification_unassessed": "unclassified_document",
        },
    )

    # Missing readable content is not a successful empty extraction.
    workflow.add_edge("unextractable_document", END)
    workflow.add_edge("unclassified_document", END)

    # ── Extraction → Critique (N12) ─────────────────────────────────────
    workflow.add_conditional_edges(
        "risk_extractor",
        route_after_risk_extraction,
        {"terminated": END, "critique": "critique", "selective_review": "selective_review"},
    )
    workflow.add_edge("selective_review", END)
    workflow.add_edge("wbs_extractor", "critique")
    workflow.add_edge("budget_parser", "critique")

    # ── Critique (N12) → retry / HITL / parallel-enrichment dispatch ────
    # Path-map keys are the logical strings returned by
    # CritiqueEvaluationService.determine_next_step. The decision
    # "stakeholder_extractor" is *physically* routed to "enrichment_dispatch"
    # so that the fan-out point is centralized.
    workflow.add_conditional_edges(
        "critique",
        _next_after_critique_v2,
        {
            "risk_extractor": "risk_extractor",
            "wbs_extractor": "wbs_extractor",
            "budget_parser": "budget_parser",
            "human_interrupt": "human_interrupt",
            "stakeholder_extractor": "enrichment_dispatch",  # logical → physical
        },
    )

    # ── HITL exit converges on the same dispatch node ───────────────────
    # (Mutually exclusive with the direct critique→dispatch path; only one
    # of these two edges fires per execution, so this is *not* a join.)
    #
    # C2PRO P0b true-resume hotfix: this used to be an UNCONDITIONAL edge,
    # so once N13 returned the run continued into enrichment and on to N17
    # regardless of what the human actually decided -- a rejection was
    # indistinguishable from an approval. Route on the decision N13 now
    # consumes from Command(resume=...). Rejection terminates at END; it
    # must never enter the fan-out below, because the list-valued join into
    # knowledge_graph would then wait on branches that never run.
    workflow.add_conditional_edges(
        "human_interrupt",
        route_after_human_interrupt,
        {
            "enrichment_dispatch": "enrichment_dispatch",
            "terminated": END,
        },
    )

    # ── Parallel fan-out from dispatch ──────────────────────────────────
    # Multiple unconditional outgoing edges from a single node = static
    # parallel dispatch in LangGraph. All three branches receive the same
    # input state and execute concurrently. The state-safety contract above
    # guarantees that branch writes are disjoint (except ``messages``, which
    # is reduced by ``add_messages``).
    workflow.add_edge("enrichment_dispatch", "stakeholder_extractor")  # branch A start
    workflow.add_edge("enrichment_dispatch", "coherence_scorer")       # branch B
    workflow.add_edge("enrichment_dispatch", "citation_validator")     # branch C

    # Branch A is internally sequential because N7 strictly depends on
    # ``extracted_stakeholders`` produced by N6.
    workflow.add_edge("stakeholder_extractor", "raci_generator")       # N6 → N7

    # ── Fan-in barrier at N10 (knowledge_graph) ─────────────────────────
    # A list-valued start edge is LangGraph's true "wait for all" join.
    # Three separate edges would let N10 fire independently as each branch
    # completes, duplicating downstream writes such as project_id/analysis_id.
    workflow.add_edge(
        ["raci_generator", "coherence_scorer", "citation_validator"],
        "knowledge_graph",
    )

    # ── Decisions before persistence: N10 → N11 → N17 → N16 → END ───────
    # N11 must exist before N17 snapshots it to analyses.result_json.
    # The N17 HITL gate remains unchanged; proposals never imply approval.
    workflow.add_edge("knowledge_graph", "decision_intelligence")
    workflow.add_edge("decision_intelligence", "save_to_db")
    workflow.add_edge("save_to_db", "final_assembler")
    workflow.add_edge("final_assembler", END)

    return workflow


# ── Infrastructure helpers ───────────────────────────────────────────────────
#
# Option-C C2 (checkpoint role boundary): runtime no longer calls
# AsyncPostgresSaver.setup() -- that DDL now runs exclusively from
# scripts/checkpoint_bootstrap.py under the owner/admin credential
# (c2pro_owner). setup() unconditionally re-issues
# `CREATE TABLE IF NOT EXISTS checkpoint_migrations` on every call regardless
# of migration state, which requires schema CREATE privilege even against an
# already-current schema -- a restricted, non-owning `c2pro_checkpoint`
# runtime role can never satisfy that. Runtime now performs a read-only
# readiness check instead (see verify_checkpoint_schema_ready below).

_checkpointer_pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]] | None = None
_checkpointer_ready = False
_checkpointer_setup_lock = asyncio.Lock()

# Deterministic checkpoint-package contract (C2-R1): the exact
# langgraph-checkpoint-postgres version validated against the checkpoint schema.
# The runtime refuses to claim readiness if the installed version differs (see
# verify_checkpoint_package_supported), so a package upgrade can never go
# unnoticed while the old floor marker still resolves.
_CHECKPOINT_PACKAGE = "langgraph-checkpoint-postgres"
_CHECKPOINT_SUPPORTED_VERSION = "3.1.2"

# The newest of AsyncPostgresSaver's built-in migrations (v9 of v0-v9) adds
# this column. Its presence is a read-only floor marker for "the checkpoint
# schema is at least current with the validated package version". Because the
# package itself is version-pinned and verified above, the floor marker is a
# consistent proxy: a version mismatch fails closed before this check runs.
_CHECKPOINT_SCHEMA_MARKER_TABLE = "checkpoint_writes"
_CHECKPOINT_SCHEMA_MARKER_COLUMN = "task_path"


class CheckpointSchemaNotReadyError(RuntimeError):
    """Raised when the checkpoint schema is missing or not fully migrated.

    This must propagate out of ensure_checkpointer_ready() rather than being
    caught and downgraded to a warning: a missing/outdated checkpoint schema
    is a deployment problem (the owner bootstrap step -- scripts/
    checkpoint_bootstrap.py -- was not run) and must be an observable startup
    failure, not a silently degraded runtime state.
    """


class CheckpointDatabaseUnavailableError(RuntimeError):
    """Raised when the checkpoint database cannot be reached at startup.

    A PostgreSQL checkpoint backend that cannot be reached during startup is
    fail-closed: the exception propagates out of ensure_checkpointer_ready()
    (and therefore out of the FastAPI lifespan) so startup fails rather than
    silently continuing with in-memory checkpointing. ``_checkpointer_ready``
    stays False, so a later process restart re-attempts the connection.
    """


class CheckpointPackageVersionMismatchError(RuntimeError):
    """Raised when the installed checkpoint package differs from the validated version.

    Guards the deterministic package contract: a package upgraded silently
    while the old floor marker still resolves must fail closed instead of
    claiming readiness.
    """


def _async_postgres_saver_factory() -> AsyncPostgresSaverFactory:
    """Load the saver across the two supported LangGraph module layouts."""
    try:
        module = import_module("langgraph.checkpoint.postgres.aio")
    except ImportError:
        module = import_module("langgraph.checkpoint.postgres")
    return cast(AsyncPostgresSaverFactory, module.AsyncPostgresSaver)


def _checkpoint_pool_conninfo() -> str:
    """Resolve and log the checkpoint runtime DSN (never silently falls back)."""
    from src.config import settings

    if settings.checkpoint_database_url_is_fallback:
        logger.warning(
            "checkpoint_dsn_fallback",
            reason=(
                "CHECKPOINT_DATABASE_URL is not set; falling back to DATABASE_URL. "
                "TRANSITIONAL -- scheduled for removal once C3 provisions a dedicated "
                "c2pro_checkpoint credential in every environment."
            ),
        )
    else:
        logger.info("checkpoint_dsn_dedicated", reason="using CHECKPOINT_DATABASE_URL")
    return settings.checkpoint_database_url_async.replace("postgresql+asyncpg://", "postgresql://")


def _build_checkpointer() -> BaseCheckpointSaver[str]:
    """
    Build a checkpointer for persistent state management.

    For PostgreSQL, uses AsyncPostgresSaver with connection pool.
    Falls back to MemorySaver for SQLite or if postgres package not installed.

    Note: The pool is created with min_size=0, max_size=10 to avoid blocking on sync initialization.
    The pool will automatically open connections as needed.

    Uses settings.checkpoint_database_url_async (not database_url_async) --
    see _checkpoint_pool_conninfo for the TRANSITIONAL fallback contract.
    """
    from src.config import settings

    if settings.checkpoint_database_url_async.startswith("sqlite"):
        logger.warning("checkpointer_fallback", reason="SQLite not supported for postgres checkpointer")
        from langgraph.checkpoint.memory import MemorySaver
        return MemorySaver()

    try:
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool

        global _checkpointer_pool
        if _checkpointer_pool is None:
            conn_string = _checkpoint_pool_conninfo()

            # String form: cast()'s type argument is evaluated at runtime, and
            # AsyncConnection is only imported under TYPE_CHECKING.
            _checkpointer_pool = cast(
                "AsyncConnectionPool[AsyncConnection[dict[str, Any]]]",
                AsyncConnectionPool(
                    conninfo=conn_string,
                    min_size=0,
                    max_size=10,
                    open=False,
                    kwargs={
                        "autocommit": True,
                        # Disable prepared statements entirely for PgBouncer/Railway pooler compatibility.
                        "prepare_threshold": None,
                        "row_factory": dict_row,
                    },
                ),
            )

        return _async_postgres_saver_factory()(conn=_checkpointer_pool)
    except ImportError as e:
        logger.warning(
            "checkpointer_fallback",
            reason=f"langgraph-checkpoint-postgres dependencies not installed: {e}, using MemorySaver",
        )
        from langgraph.checkpoint.memory import MemorySaver

        return MemorySaver()


def verify_checkpoint_package_supported() -> None:
    """Fail closed if the installed checkpoint package differs from the validated version.

    Guards the deterministic package/schema contract: a package upgraded
    silently (while the old floor marker still resolves) must raise rather than
    claim readiness. Exact-string match against the version pinned in
    requirements.txt.
    """
    try:
        installed = version(_CHECKPOINT_PACKAGE)
    except PackageNotFoundError as exc:
        raise CheckpointPackageVersionMismatchError(
            f"Checkpoint package {_CHECKPOINT_PACKAGE!r} is not installed; "
            f"the supported/validated version is {_CHECKPOINT_SUPPORTED_VERSION!r}."
        ) from exc
    if installed != _CHECKPOINT_SUPPORTED_VERSION:
        raise CheckpointPackageVersionMismatchError(
            f"Installed {_CHECKPOINT_PACKAGE} {installed!r} differs from the "
            f"supported/validated version {_CHECKPOINT_SUPPORTED_VERSION!r}; "
            f"re-pin the package and re-run scripts/checkpoint_bootstrap.py."
        )


async def verify_checkpoint_schema_ready(
    pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]],
) -> bool:
    """Read-only check: does the checkpoint schema contain the floor marker column?

    Queries information_schema.columns for the column added by the newest of
    AsyncPostgresSaver's built-in migrations. information_schema.columns only
    lists columns of tables the connecting role has privileges on, so this
    requires SELECT on the checkpoint tables themselves (which the
    c2pro_checkpoint role is granted) but never requires access to
    checkpoint_migrations or any DDL right -- exactly the c2pro_checkpoint
    contract this slice establishes. Never issues DDL.
    """
    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s AND column_name = %s",
            (_CHECKPOINT_SCHEMA_MARKER_TABLE, _CHECKPOINT_SCHEMA_MARKER_COLUMN),
        )
        row = await cur.fetchone()
        return row is not None


async def ensure_checkpointer_ready() -> None:
    """Verify (read-only) that the checkpoint backend is ready -- exactly once.

    Does NOT run AsyncPostgresSaver.setup() and never issues DDL: schema
    provisioning/migration is the owner's job (scripts/checkpoint_bootstrap.py
    under the c2pro_owner credential), run at deploy/bootstrap time before the
    application starts.

    Fail-closed contract for a configured PostgreSQL checkpoint backend:
      - an installed checkpoint package whose version differs from the
        supported/validated version raises CheckpointPackageVersionMismatchError;
      - a database connectivity failure (pool open or readiness query) raises
        CheckpointDatabaseUnavailableError;
      - a reachable database whose checkpoint schema is not current raises
        CheckpointSchemaNotReadyError.

    None of these set ``_checkpointer_ready``, so a later process restart can
    retry once the underlying cause is resolved. MemorySaver is used only when
    the application deliberately selects it (SQLite, or missing optional
    package) -- never as an implicit connectivity fallback.
    """
    global _checkpointer_ready

    if _checkpointer_ready:
        return

    app = get_graph_app()
    checkpointer = getattr(app, "checkpointer", None)
    if checkpointer is None:
        return

    if _checkpointer_pool is None:
        # Non-Postgres checkpointer (MemorySaver selected explicitly) -- nothing to verify.
        _checkpointer_ready = True
        return

    verify_checkpoint_package_supported()

    async with _checkpointer_setup_lock:
        if _checkpointer_ready:
            return

        try:
            if getattr(_checkpointer_pool, "closed", False):
                await _checkpointer_pool.open()
        except Exception as exc:
            raise CheckpointDatabaseUnavailableError(
                "Could not reach the checkpoint database during startup."
            ) from exc

        try:
            ready = await verify_checkpoint_schema_ready(_checkpointer_pool)
        except Exception as exc:
            raise CheckpointDatabaseUnavailableError(
                "Could not verify the checkpoint schema during startup."
            ) from exc

        if not ready:
            raise CheckpointSchemaNotReadyError(
                f"Checkpoint schema is missing or not fully migrated: "
                f"{_CHECKPOINT_SCHEMA_MARKER_TABLE}.{_CHECKPOINT_SCHEMA_MARKER_COLUMN} not found. "
                f"Run scripts/checkpoint_bootstrap.py with the c2pro_owner credential "
                f"before starting the application."
            )

        _checkpointer_ready = True
        logger.info("langgraph_checkpointer_ready", checkpointer_type=type(checkpointer).__name__)


async def close_checkpointer_resources() -> None:
    """Close pooled DB resources used by the checkpointer on app shutdown."""
    global _checkpointer_pool, _checkpointer_ready, _graph_app

    if _checkpointer_pool is None:
        _graph_app = None
        return

    await _checkpointer_pool.close()
    _checkpointer_pool = None
    _checkpointer_ready = False
    _graph_app = None


def _persist_graph_diagram(app: ProjectGraph) -> None:
    from src.config import settings

    try:
        png_bytes = app.get_graph().draw_png(None)
    except Exception:
        logger.warning("langgraph_diagram_failed", exc_info=True)
        return

    output_dir = Path(settings.local_storage_path) / "graphs"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "langgraph.png"
    output_path.write_bytes(png_bytes)
    logger.info("langgraph_diagram_written", path=str(output_path))


def compile_workflow(
    checkpointer: Checkpointer = None,
    persist_diagram: bool = True,
) -> ProjectGraph:
    workflow = build_workflow()
    app = workflow.compile(checkpointer=checkpointer)
    if persist_diagram:
        _persist_graph_diagram(app)
    return app


def get_graph_app() -> ProjectGraph:
    global _graph_app
    if _graph_app is not None:
        return _graph_app

    # Disable diagram persistence to avoid pygraphviz dependency
    _graph_app = compile_workflow(checkpointer=_build_checkpointer(), persist_diagram=False)
    return _graph_app


def _needs_rebinding(review: Any, thread_id: str) -> bool:
    """Whether this attempt must (re)bind the review's checkpoint lineage.

    #758. Keyed on the LINEAGE, not on the checkpoint id:

    * nothing bound yet -> bind;
    * bound to a DIFFERENT thread -> re-bind. Threads are authority-scoped,
      so a different thread means a different processing attempt: this
      attempt owns the review now and the recorded lineage belongs to a
      superseded one.
    * bound within THIS thread -> leave it alone, even though `aget_state`
      may now report a later checkpoint on the same lineage. The bound
      checkpoint is the interrupt point resume must replay; sliding the
      binding forward within an attempt would move it off that point.
    """
    if not review.metadata.get("checkpoint_id"):
        return True
    recorded_thread: str | None = review.metadata.get("thread_id")
    return recorded_thread != thread_id


async def _persist_real_checkpoint_id(
    app: ProjectGraph,
    config: RunnableConfig,
    *,
    thread_id: str,
    document_id: str | None,
    tenant_id: str | None,
) -> None:
    """Attach the REAL LangGraph checkpoint id to the pending ReviewItem.

    Must run strictly AFTER ``app.ainvoke`` returns: the checkpointer only
    persists the interrupt checkpoint as part of that call, so querying
    state any earlier would read a stale (pre-interrupt) or empty snapshot.
    ``aget_state`` returns a ``StateSnapshot`` whose
    ``config["configurable"]["checkpoint_id"]`` is the checkpointer's own,
    durable, resumable identifier -- never fabricated here (C2PRO P0b HITL
    resume hotfix, section 2).

    Best-effort: human_interrupt_node already created the pending review
    with a stable thread_id, which alone is sufficient for
    CheckpointService.load_checkpoint (it loads the latest checkpoint for a
    thread when no checkpoint_id is given). A failure here must not fail the
    graph run -- it only means checkpoint_id stays unset and resume falls
    back to thread_id-only.

    #758: the review is RE-BOUND when the lineage it currently records is
    not this attempt's. A takeover legitimately inherits a review created
    (and possibly already bound) by the attempt it replaced, and the old
    "bind only when nothing is bound yet" guard left that review pointing at
    the superseded attempt's checkpoint forever.

    Reading state before opening the fenced transaction is safe now that
    threads are authority-scoped: ``config`` names THIS attempt's thread, so
    ``aget_state`` cannot observe another attempt's checkpoint no matter how
    long the stale writer keeps appending. The binding itself is still
    fenced, so a worker that lost authority between the read and the write
    commits nothing.

    A rebind here also re-stamps the review's processing lineage from this
    attempt's #711 grant. Moving the thread without it would leave the row
    naming THIS attempt's thread beside the SUPERSEDED attempt's generation
    and fence -- a contradiction that :mod:`src.core.resume_lineage` reads as
    "not current", stranding a review this attempt legitimately owns.
    """
    if not document_id or not tenant_id:
        return
    try:
        snapshot = await app.aget_state(config)
        checkpoint_id = (snapshot.config or {}).get("configurable", {}).get("checkpoint_id")
    except Exception:
        logger.warning("checkpoint_id_capture_failed", thread_id=thread_id, exc_info=True)
        return
    if not checkpoint_id:
        return

    try:
        from uuid import UUID

        from src.analysis.adapters.graph.dependencies import get_hitl_service_for_graph
        from src.core.database import get_session_with_tenant
        from src.core.processing_authority import current_authority, fence_current
        from src.core.resume_lineage import authority_lineage

        async with get_session_with_tenant(UUID(tenant_id)) as session:
            # #711: only the current processing owner may bind a checkpoint.
            await fence_current(session)
            service = get_hitl_service_for_graph(session=session, tenant_id=UUID(tenant_id))
            review = await service.review_queue_repo.find_active_review(
                document_id=UUID(document_id),
                review_type="analysis_critique",
            )
            if review is not None and _needs_rebinding(review, thread_id):
                superseded_thread = review.metadata.get("thread_id")
                rebound = superseded_thread is not None and superseded_thread != thread_id
                if rebound:
                    # Take the lineage over first, as its own statement: it is
                    # the only way to move the (thread, generation, fence)
                    # identity together and to null the superseded checkpoint
                    # id, which update_review_item deliberately cannot do.
                    generation, fencing_token = authority_lineage(current_authority())
                    await service.review_queue_repo.claim_checkpoint_lineage(
                        row_id=UUID(str(review.metadata["row_id"])),
                        thread_id=thread_id,
                        lineage_generation=generation,
                        lineage_fencing_token=fencing_token,
                    )
                review.metadata["checkpoint_id"] = checkpoint_id
                # Overwrite, never setdefault: after a takeover the recorded
                # thread is the SUPERSEDED attempt's, and leaving it would
                # point resume at a lineage this review no longer owns.
                review.metadata["thread_id"] = thread_id
                # C2PRO P0b reprocess/persist hotfix: a LEGACY row being
                # adopted here (created before thread_id/checkpoint_id
                # existed, or by a dedup hit on an even older row) may never
                # have had tenant_id embedded in its metadata either --
                # ResumeWorkflowUseCase needs it after approval to mark the
                # document ANALYZED. Backfill it from what this function
                # already knows to be true, never fabricated.
                review.metadata.setdefault("tenant_id", tenant_id)
                await service.review_queue_repo.update_review_item(review)
                logger.info(
                    "checkpoint_id_persisted",
                    thread_id=thread_id,
                    checkpoint_id=checkpoint_id,
                    document_id=document_id,
                    # A rebind means this attempt took the review over from
                    # another lineage: worth seeing in the log, because it is
                    # the moment a stale attempt stops being resumable.
                    rebound_from_thread_id=superseded_thread if rebound else None,
                )
    except Exception:
        logger.warning("checkpoint_id_persist_failed", thread_id=thread_id, exc_info=True)


async def run_orchestration(initial_state: dict[str, Any], thread_id: str) -> dict[str, Any]:
    """
    Run the LangGraph orchestration workflow with the given initial state.

    Args:
        initial_state: Dictionary containing the initial state for the workflow
        thread_id: Unique identifier for this thread (used for checkpointing)

    Returns:
        Dictionary containing the final state after workflow execution

    """
    await ensure_checkpointer_ready()
    app = get_graph_app()

    # Build run name from state for checkpoint identification
    project_id = initial_state.get("project_id", "unknown")
    doc_type = initial_state.get("doc_type", "document")
    run_name = f"C2Pro_Orchestration_{doc_type}_{project_id[:8] if project_id != 'unknown' else 'new'}"

    # Configure the thread for checkpointing
    config: RunnableConfig = {
        "configurable": {
            "thread_id": thread_id
        },
        "run_name": run_name,
        "tags": ["c2pro", "orchestration", doc_type],
        "metadata": {
            "project_id": project_id,
            "thread_id": thread_id,
        },
    }

    # Invoke the graph with the initial state
    # A budgeted N12 call is permitted only if its predecessor checkpoint
    # has been COMMITTED before N12 executes. LangGraph's async durability
    # mode can otherwise leave the N12 parent state not yet visible in PG.
    # Graph state may contain original document text. Never export it to tracing.
    with tracing_context(enabled=False, parent=False):
        if os.getenv("C2PRO_N12_CHECKPOINT_ESCROW") == "1":
            result = await app.ainvoke(
                cast(ProjectState, initial_state), config, durability="sync"
            )
        else:
            result = await app.ainvoke(cast(ProjectState, initial_state), config)

    logger.info(
        "orchestration_completed",
        thread_id=thread_id,
        project_id=result.get("project_id"),
        doc_type=result.get("doc_type"),
        human_approval_required=result.get("human_approval_required", False),
    )

    if result.get("human_approval_required") and not result.get("selective_review_completed"):
        await _persist_real_checkpoint_id(
            app,
            config,
            thread_id=thread_id,
            document_id=result.get("document_id"),
            tenant_id=result.get("tenant_id"),
        )

    return cast(dict[str, Any], result)
