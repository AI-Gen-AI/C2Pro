"""
Use case for resuming LangGraph workflows after HITL approval/rejection.
Part of TASK-BCK-024: Implement HITL workflow resume mechanism after approval.
Part of TASK-BCK-031: Implement LangGraph checkpoint restoration for HITL resume workflow.
Refers to Suite ID: TS-BCK-032-001.
"""
from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any
from uuid import UUID

import structlog
from langgraph.types import Command
from langsmith import tracing_context

if TYPE_CHECKING:
    from src.modules.hitl.adapters.checkpoint_service import CheckpointService

from src.analysis.adapters.persistence.n4_approval import N4CoverageGapsError as N4CoverageGapsError
from src.analysis.domain.n4_failure_kinds import (
    N4_COVERAGE_SCHEMA_VERSION,
    N4_ITEM_DATA_COVERAGE_KEY,
    N4_METADATA_COVERAGE_KEY,
    N4CoverageStatus,
    N4GapResolution,
)
from src.core import resume_lineage
from src.core.checkpoint_lineage import is_legacy_shared_analysis_thread
from src.core.observability.monitoring import (
    record_hitl_checkpoint_load_error,
    record_hitl_resume_attempt,
    record_hitl_resume_error,
    record_hitl_resume_latency,
    record_hitl_workflow_resume_error,
)
from src.modules.hitl.adapters.persistence.resume_ownership import (
    DEFAULT_LEASE_SECONDS,
    FinalizedCorrection,
    GraphCompletedMarker,
    Ownership,
    Phase,
    acquire,
    decision_hash,
    finalize_v3,
    get_graph_completed_marker,
    mark_graph_completed,
    record_failure,
    renew,
    verify_trust_binding,
)
from src.modules.hitl.adapters.persistence.resume_recovery import (
    RecoveryOutcome as RecoveryOutcome,
)
from src.modules.hitl.adapters.persistence.resume_recovery import (
    ResumeRecoveryRequest as ResumeRecoveryRequest,
)
from src.modules.hitl.adapters.persistence.resume_recovery import (
    acquire_for_reconciliation,
)
from src.modules.hitl.application.approval_authority import (
    ApprovalAuthority,
    recorded_durable_approval,
    require_reconciled_approval,
)
from src.modules.hitl.application.final_decision_authorization import (
    AuthorizedFinalDecider,
    FinalDecisionNotAuthorized,
)
from src.modules.hitl.application.project_review_authorization import (
    ProjectCapability,
    ProjectReviewAuthorizer,
)
from src.modules.hitl.domain.entities import (
    AWAITING_DECISION_STATUSES,
    ReviewItem,
    ReviewStatus,
)
from src.modules.hitl.ports.review_queue_repository import IReviewQueueRepository

logger = structlog.get_logger()


def _as_uuid_or_none(value: Any) -> UUID | None:
    """Parse an analysis id defensively.

    The completion marker is evidence, not a foreign key: a state that
    carries an unparseable analysis id must not abort an otherwise healthy
    resume -- the phase transition itself is what recovery depends on.
    """
    if not value:
        return None
    try:
        return UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        logger.warning("hitl_resume_unparseable_analysis_id", analysis_id=str(value))
        return None


class WorkflowDecision(StrEnum):
    """Decision for workflow resumption."""
    APPROVE = "approve"
    REJECT = "reject"


@dataclass(frozen=True)
class ResumeWorkflowRequest:
    """Request to resume a workflow after HITL review."""
    decision: WorkflowDecision
    feedback: str
    # C2PRO P0b HITL approve/resume hotfix: the authenticated reviewer's
    # display name, when the caller has one (e.g. the /queue/{item_id}/approve
    # route, which requires a signed-in user). Optional and defaulted so the
    # pre-existing /resume/{review_id} route (which has no user identity
    # today) keeps working unchanged.
    approved_by: str | None = None
    # The server-authenticated human who takes this FINAL decision (HIGH finding: VIEWER/API could approve to TRUSTED,
    # and /resume carried no actor). ``execute`` refuses any request without it; the reconciler's ``recover()`` does
    # not use ``execute`` -- it completes a decision a human already recorded, it never creates one.
    decider: AuthorizedFinalDecider | None = None


@dataclass(frozen=True)
class ResumeWorkflowResponse:
    """Response from workflow resumption."""
    review_id: UUID
    status: str  # "resumed", "approved", "rejected", "terminated"
    message: str



def _n4_coverage_identity(coverage: Any) -> dict[str, Any]:
    """Reject unknown N4 runs before interpreting gap counters."""
    if not isinstance(coverage, dict) or coverage.get("schema_version") != N4_COVERAGE_SCHEMA_VERSION:
        raise N4CoverageGapsError(pending_windows=0)
    if coverage.get("status") not in {status.value for status in N4CoverageStatus}:
        raise N4CoverageGapsError(pending_windows=0)
    if coverage["status"] == N4CoverageStatus.INCOMPLETE:
        raise N4CoverageGapsError(
            pending_windows=len(coverage.get("gap_windows", []))
            if isinstance(coverage.get("gap_windows"), list) else 0
        )
    if not isinstance(coverage.get("run_id"), str) or not coverage["run_id"]:
        raise N4CoverageGapsError(pending_windows=0)
    if not isinstance(coverage.get("source_sha256"), str) or not coverage["source_sha256"]:
        raise N4CoverageGapsError(pending_windows=0)
    return coverage


def _n4_coverage_shape(coverage: dict[str, Any]) -> tuple[int, int, list[Any], list[Any]]:
    """Read counters and evidence lists without coercing invalid types."""
    total, examined = coverage.get("total_windows"), coverage.get("examined_windows")
    if (
        type(total) is not int or type(examined) is not int
        or total <= 0 or examined < 0 or examined > total
    ):
        raise N4CoverageGapsError(pending_windows=0)
    gap_windows, gaps = coverage.get("gap_windows"), coverage.get("gaps")
    if not isinstance(gap_windows, list) or not isinstance(gaps, list):
        raise N4CoverageGapsError(pending_windows=0)
    return total, examined, gap_windows, gaps


def _n4_checked_ordinal(ordinal: Any, total: int) -> int:
    """Accept only persisted integer ordinals, never bool or a coerced value."""
    if type(ordinal) is not int or ordinal < 0 or ordinal > total:
        raise N4CoverageGapsError(pending_windows=0)
    return ordinal


def _n4_gap_resolution_sets(
    gap_windows: list[Any], gaps: list[Any], total: int,
) -> tuple[set[int], set[int]]:
    """Resolve only original ledger gaps; OPEN dominates conflicting closure."""
    original_gaps = {_n4_checked_ordinal(ordinal, total) for ordinal in gap_windows}
    open_gaps: set[int] = set()
    closed_gaps: set[int] = set()
    for gap in gaps:
        if not isinstance(gap, dict):
            raise N4CoverageGapsError(pending_windows=0)
        ordinal = _n4_checked_ordinal(gap.get("ordinal"), total)
        resolution = gap.get("resolution")
        if resolution == N4GapResolution.OPEN:
            open_gaps.add(ordinal)
        elif resolution == N4GapResolution.CLOSED_MANUALLY:
            if any(
                not isinstance(gap.get(field), str) or not gap[field].strip()
                for field in ("closed_reason", "closed_by", "closed_at")
            ):
                raise N4CoverageGapsError(pending_windows=1)
            closed_gaps.add(ordinal)
        else:
            raise N4CoverageGapsError(pending_windows=0)

    # Forged manual closures must never reduce a missing-window deficit.
    if closed_gaps - original_gaps:
        raise N4CoverageGapsError(pending_windows=0)
    closed_gaps.difference_update(open_gaps)
    open_gaps.update(original_gaps - closed_gaps)
    return open_gaps, closed_gaps


def _n4_uncovered_windows(coverage: Any) -> int:
    """Validate persisted JV1-A1 coverage; unknown evidence fails closed.

    The original gap ledger remains authoritative. A16 may close only its
    entries with attributable, auditable CLOSED_MANUALLY evidence.
    """
    identified = _n4_coverage_identity(coverage)
    total, examined, gap_windows, gaps = _n4_coverage_shape(identified)
    open_gaps, closed_gaps = _n4_gap_resolution_sets(gap_windows, gaps, total)
    return max(0, len(open_gaps), total - examined - len(closed_gaps))


def require_n4_coverage_ready(review_item: Any, *, approve: bool) -> None:
    """Early A15 snapshot diagnostics only; never grant a ledger-backed approval.

    A16c revalidates the live ledger and exact review inside the decision
    transaction. Rejection and pre-N4 legacy reviews remain compatible.
    """
    if not approve:
        return
    metadata = getattr(review_item, "metadata", None) or {}
    item_data = getattr(review_item, "item_data", None) or {}
    coverage_records = [
        source[key] for source, key in (
            (metadata, N4_METADATA_COVERAGE_KEY),
            (item_data, N4_ITEM_DATA_COVERAGE_KEY),
        )
        if isinstance(source, dict) and key in source
    ]
    if not coverage_records:
        return

    # If both projections exist they must belong to the same N4 run/source.
    # Treat a mismatch as an unsafe rebind rather than choosing the nicer one.
    identities = {
        (record.get("run_id"), record.get("source_sha256"))
        for record in coverage_records if isinstance(record, dict)
    }
    if any(not isinstance(record, dict) for record in coverage_records) or len(identities) != 1:
        raise N4CoverageGapsError(pending_windows=0)
    pending = max(_n4_uncovered_windows(record) for record in coverage_records)
    if pending:
        raise N4CoverageGapsError(pending_windows=pending)



class ResumeWorkflowUseCase:
    """
    Handles resumption of LangGraph workflows after HITL approval/rejection.

    Flow:
    1. Load review item by ID
    2. Validate review item is in pending status
    3. Load LangGraph checkpoint from PostgreSQL (TASK-BCK-031)
    4. Update review item status and decision
    5. Inject approval/rejection into state.human_feedback (TASK-BCK-031)
    6. Resume workflow from human_interrupt_node or terminate (TASK-BCK-031)
    7. Return response
    """

    _DESCENDANT_SCAN_LIMIT = 50

    _ERR_NOT_FOUND = "Review item {review_id} not found"
    _ERR_ALREADY_CLAIMED = (
        "Review item {review_id} is already being resumed by another request"
    )
    _ERR_CONTRADICTORY_DECISION = (
        "Review item {review_id} was already {stored} by a human; a {requested} decision cannot "
        "replace it"
    )
    _ERR_OPERATOR_REQUIRED = (
        "Review item {review_id} needs operator intervention and will not be "
        "resumed automatically"
    )
    _ERR_NOT_TERMINAL = (
        "Resume of review {review_id} (thread {thread_id}) did not reach a terminal "
        "graph state; refusing to report completion"
    )
    _ERR_INTERRUPT_NOT_CONSUMED = (
        "Resume did not consume the human interrupt for review {review_id} "
        "(thread {thread_id}); the workflow did not advance"
    )
    _ERR_DOWNSTREAM_INCOMPLETE = (
        "Resume of review {review_id} (thread {thread_id}) did not reach durable "
        "persistence; no analysis was produced"
    )
    _ERR_NOT_PENDING = "Review item {review_id} is not in pending status (current: {status})"
    _ERR_MISSING_THREAD_ID = "Review item {review_id} missing thread_id for workflow resumption"
    _ERR_ALREADY_PROCESSED = "Review item {review_id} already processed (status: {status})"
    _ERR_CHECKPOINT_NOT_FOUND = "Checkpoint not found for thread_id {thread_id}"
    _ERR_SHARED_LINEAGE_NO_CHECKPOINT = (
        "Review item {review_id} records the shared pre-#758 analysis lineage "
        "{thread_id} with no checkpoint id. That thread was shared across "
        "processing attempts, so resuming its latest checkpoint could replay a "
        "superseded attempt; it needs an exact checkpoint id (operator repair)."
    )
    # #758: the lineage this request was authorized against stopped being the
    # review's current one. Refusing is the point -- the alternative is
    # resuming a checkpoint a newer revision or attempt has already
    # invalidated -- so the message says what happened and what happens next,
    # rather than reading as a transient "try again".
    _ERR_LINEAGE_SUPERSEDED = (
        "Review item {review_id} can no longer be resumed through the checkpoint "
        "lineage {thread_id} ({reason}): a newer processing attempt or document "
        "generation owns this document now, so this decision was NOT recorded. "
        "The current attempt presents its own review when it reaches the "
        "human-review gate."
    )

    #: Acquisition refusals that mean "the lineage moved", not "somebody else
    #: is working on it". Kept as data so `execute` cannot drift from the
    #: reasons `resume_lineage` actually produces.
    _LINEAGE_REFUSALS = frozenset(
        {
            resume_lineage.REVIEW_LINEAGE_REBOUND,
            resume_lineage.REVIEW_LINEAGE_NOT_CURRENT,
            resume_lineage.OPERATION_LINEAGE_SUPERSEDED,
            resume_lineage.REVIEW_ROW_MISSING,
        }
    )

    def __init__(
        self,
        review_queue_repo: IReviewQueueRepository,
        checkpoint_service: CheckpointService | None = None,
        graph_app: Any = None,
        claim_session_factory: Any = None,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        fault: Any = None,
        project_authorizer: ProjectReviewAuthorizer | None = None,
    ) -> None:
        """
        Initialize use case with dependencies.

        Args:
            review_queue_repo: Repository for review items
            checkpoint_service: Service for loading checkpoints (optional, created if None)
            graph_app: LangGraph compiled graph app (optional, loaded if None)
        """
        self.review_queue_repo = review_queue_repo
        self._checkpoint_service = checkpoint_service
        self._graph_app = graph_app
        # Optional injection point for the durable operation store's own
        # short-lived sessions (tests supply the test session factory).
        self._claim_session_factory = claim_session_factory
        self._lease_seconds = lease_seconds
        # Deterministic crash-point injection (tests only). Called with a
        # named checkpoint; raising from it simulates hard process loss at
        # that exact durability boundary.
        self._fault = fault
        # S5-02: the ONE per-project authority. Built lazily from the repository's own request-scoped session unless a
        # caller injects one; with neither, a final decision FAILS CLOSED (ProjectAuthorizationUnavailable).
        self._project_authorizer = project_authorizer

    async def _require_project_approval(self, review_item: Any, decider: AuthorizedFinalDecider) -> None:
        """APPROVE_CANDIDATE on the review row's OWN project (read from the row, never from the request)."""
        authorizer = self._project_authorizer or ProjectReviewAuthorizer.for_repository(self.review_queue_repo)
        raw = (review_item.metadata or {}).get("project_id")
        try:
            project_id = UUID(str(raw)) if raw else None
        except ValueError:
            project_id = None
        await authorizer.require(
            tenant_id=decider.tenant_id,
            user_id=decider.user_id,
            project_id=project_id,
            capability=ProjectCapability.APPROVE_CANDIDATE,
        )

    async def _require_reconciled_approval(
        self, review_item: Any, request: ResumeWorkflowRequest, row_id: UUID
    ) -> ApprovalAuthority | None:
        if request.decision is not WorkflowDecision.APPROVE or not isinstance(request.decider, AuthorizedFinalDecider):
            return None
        authorizer = self._project_authorizer or ProjectReviewAuthorizer.for_repository(self.review_queue_repo)
        if not hasattr(authorizer, "session"):  # an injected authorizer without a database (mechanics-only suites)
            return None
        # N17_DURABLE / GRAPH_COMPLETED recovery is the SAME human decision.
        # N17 may have already promoted its artifact to TRUSTED. The ordinary
        # reconciler selects only PROPOSED artifacts and would reject an
        # otherwise valid crash-safe retry before acquiring ownership.
        # A first-time approval remains subject to the full S5-04 ledger gate.
        durable, saved_authority = await recorded_durable_approval(
            authorizer,
            tenant_id=request.decider.tenant_id,
            user_id=request.decider.user_id,
            review_row_id=row_id,
            decision_hash=decision_hash(request.decision.value, request.feedback),
        )
        if durable:
            return saved_authority
        return await require_reconciled_approval(
            authorizer, tenant_id=request.decider.tenant_id, user_id=request.decider.user_id,
            review_row_id=row_id, review_metadata=getattr(review_item, "metadata", None),
        )

    async def _heartbeat_loop(self, ownership: Ownership) -> None:
        """Renew the lease while the graph runs.

        Without this, a genuinely healthy long-running resume would look
        abandoned once the TTL elapsed and could be taken over mid-flight.
        The lease therefore only expires when a worker actually stopped.

        Renewal is fenced like every other write: it only renews while this
        attempt is still the current one, so a worker that was taken over
        cannot resurrect its own lease.
        """
        interval = max(1.0, self._lease_seconds / 3)
        while True:
            await asyncio.sleep(interval)
            try:
                await renew(
                    ownership=ownership,
                    lease_seconds=self._lease_seconds,
                    session_factory=self._claim_session_factory,
                )
            except Exception:  # noqa: BLE001 - never let telemetry kill a resume
                logger.warning(
                    "hitl_resume_heartbeat_failed",
                    operation_id=str(ownership.operation_id),
                    attempt_id=str(ownership.attempt_id),
                    exc_info=True,
                )

    @staticmethod
    def _document_id_for(review_item: Any, resumed_state: dict[str, Any]) -> UUID | None:
        """The document this review gates.

        Metadata first (set by human_interrupt_node), then the resumed
        state. Finalization refuses to report success when an approval
        cannot resolve it, rather than silently skipping the ANALYZED
        transition and leaving Health unavailable.
        """
        raw = (review_item.metadata or {}).get("document_id") or (
            review_item.item_data or {}
        ).get("document_id")
        if not raw and isinstance(resumed_state, dict):
            raw = resumed_state.get("document_id")
        return UUID(str(raw)) if raw else None

    @staticmethod
    def _row_id_for(review_item: Any, review_id: UUID) -> UUID:
        """The review's TRUE row primary key.

        metadata["row_id"] is the persistent row identity threaded through
        the domain layer (item_id is a business key and is NOT unique across
        legacy duplicates -- see SqlAlchemyReviewQueueRepository._to_domain).
        The operation must address the exact row, never a sibling.
        """
        row_id_raw = (review_item.metadata or {}).get("row_id")
        return UUID(str(row_id_raw)) if row_id_raw else review_id

    def _tenant_id_for(self, review_item: Any) -> UUID:
        """Tenant that owns this review.

        Prefers the row's own metadata, but falls back to the repository's
        tenant scope: legacy rows created before thread/checkpoint tracking
        existed often carry no tenant_id in metadata (exactly why
        _persist_real_checkpoint_id backfills it). The repository is already
        tenant-scoped and the review was resolved THROUGH that scope, so it
        is an authoritative -- and equally isolated -- source.
        """
        tenant_raw = (review_item.metadata or {}).get("tenant_id")
        if tenant_raw:
            return UUID(str(tenant_raw))
        repo_tenant = getattr(self.review_queue_repo, "tenant_id", None)
        if repo_tenant:
            return UUID(str(repo_tenant))
        raise ValueError(
            "Review item has no resolvable tenant; cannot claim a resume safely."
        )

    def _assert_interrupt_consumed(
        self, resumed_state: Any, *, review_id: UUID, thread_id: str
    ) -> None:
        """A resume that returns another __interrupt__ did not advance.

        LangGraph signals "still interrupted" by returning __interrupt__ in
        the result rather than raising, so this must be checked explicitly
        or a non-resume is indistinguishable from a completion.
        """
        if isinstance(resumed_state, dict) and "__interrupt__" in resumed_state:
            raise RuntimeError(
                self._ERR_INTERRUPT_NOT_CONSUMED.format(
                    review_id=review_id, thread_id=thread_id
                )
            )

    def _assert_downstream_completed(
        self, resumed_state: Any, *, review_id: UUID, thread_id: str
    ) -> None:
        """An approval must have reached durable persistence (N17).

        A stale/wrong checkpoint resolves to a no-op that returns WITHOUT
        running anything and without raising, so the absence of an
        analysis_id is the honest signal that nothing was persisted.
        """
        if not isinstance(resumed_state, dict) or not resumed_state.get("analysis_id"):
            raise RuntimeError(
                self._ERR_DOWNSTREAM_INCOMPLETE.format(
                    review_id=review_id, thread_id=thread_id
                )
            )

    def _get_checkpoint_service(self) -> CheckpointService:
        """Get or create checkpoint service lazily."""
        if self._checkpoint_service is None:
            from src.analysis.adapters.graph.workflow import get_graph_app
            from src.modules.hitl.adapters.checkpoint_service import CheckpointService

            _gga: Any = get_graph_app
            graph_app = _gga()
            checkpointer = getattr(graph_app, "checkpointer", None)
            if checkpointer is None:
                raise RuntimeError("Graph app has no checkpointer configured")
            self._checkpoint_service = CheckpointService(checkpointer)
        return self._checkpoint_service

    def _get_graph_app(self) -> Any:
        """Get graph app lazily."""
        if self._graph_app is None:
            from src.analysis.adapters.graph.workflow import get_graph_app

            _gga: Any = get_graph_app
            self._graph_app = _gga()
        return self._graph_app


    @staticmethod
    def _enqueue_graph_completed_snapshot(
        marker: GraphCompletedMarker, tenant_id: UUID
    ) -> None:
        """Project a committed graph completion without coupling it to the DB tx."""
        from src.core.tenants.types import require_tenant_id
        from src.temporal.application import project_snapshot_trigger
        from src.temporal.domain.project_snapshot import SnapshotTrigger

        try:
            project_snapshot_trigger.enqueue_project_snapshot(
                project_id=marker.project_id,
                tenant_id=require_tenant_id(tenant_id),
                trigger=SnapshotTrigger.GRAPH_COMPLETED,
                source_event_id=marker.event_id,
            )
        except Exception:  # noqa: BLE001 - projection cannot roll back graph truth
            logger.warning(
                "graph_completed_snapshot_enqueue_failed",
                event_id=str(marker.event_id),
                project_id=str(marker.project_id),
                exc_info=True,
            )

    @staticmethod
    def _enqueue_correction_snapshot(correction: FinalizedCorrection, tenant_id: UUID) -> None:
        """Fire-and-forget the snapshot for a committed correction event.

        Fail-open like every other projection trigger: the decision and its
        audit event are already durable, and the daily snapshot job still
        provides eventual coverage.
        """
        from src.core.tenants.types import require_tenant_id
        from src.temporal.application import project_snapshot_trigger
        from src.temporal.domain.project_snapshot import SnapshotTrigger

        try:
            project_snapshot_trigger.enqueue_project_snapshot(
                project_id=correction.project_id,
                tenant_id=require_tenant_id(tenant_id),
                trigger=SnapshotTrigger.HITL_CORRECTION,
                source_event_id=correction.event_id,
            )
        except Exception:  # noqa: BLE001 - never fail a recorded decision
            logger.warning(
                "hitl_correction_snapshot_enqueue_failed",
                event_id=str(correction.event_id),
                project_id=str(correction.project_id),
                exc_info=True,
            )

    async def _require_trust_ready(
        self, *, tenant_id: UUID, row_id: UUID, document_id: UUID | None, approve: bool
    ) -> None:
        from src.analysis.domain.trust import CandidateNotReadyError, StaleCandidateError

        try:
            await verify_trust_binding(
                tenant_id=tenant_id,
                review_row_id=row_id,
                document_id=document_id,
                approved=approve,
                session_factory=self._claim_session_factory,
            )
        except CandidateNotReadyError:
            record_hitl_resume_error("candidate_not_ready")
            raise
        except StaleCandidateError as exc:
            record_hitl_resume_error("stale_candidate")
            raise ValueError(str(exc)) from exc

    @staticmethod
    async def _enqueue_trusted_project_graph(commit: Any) -> None:
        """Canonical Tier-2 hand-off for a newly trusted candidate (#714).

        Best-effort fast path only. The trusted commit wrote a durable
        projection obligation in the same transaction
        (system_recovery.trusted_projection_index); if this enqueue is lost,
        the ``project_graph.reconcile_trusted_projections`` beat task
        re-dispatches it, and only a completed ProjectGraph run clears it.
        Honours the per-tenant ProjectGraph flag.
        """
        from src.core.tasks.project_graph_tasks import enqueue_project_graph
        from src.core.tenants.types import require_tenant_id

        try:
            await enqueue_project_graph(
                project_id=commit.project_id,
                tenant_id=require_tenant_id(str(commit.tenant_id)),
            )
        except Exception:  # noqa: BLE001 - never fail a recorded decision
            logger.warning(
                "hitl_trusted_project_graph_enqueue_failed",
                artifact_id=str(commit.binding.artifact_id),
                project_id=str(commit.project_id),
                exc_info=True,
            )

    @staticmethod
    def _project_id_for(review_item: Any) -> UUID | None:
        """The project this review belongs to (evidence, not a key)."""
        raw = (review_item.metadata or {}).get("project_id") or (
            review_item.item_data or {}
        ).get("project_id")
        return UUID(str(raw)) if raw else None

    async def _attempt_resume_config(
        self,
        *,
        checkpoint_service: CheckpointService,
        graph_app: Any,
        ownership: Ownership,
        thread_id: str,
        restored: Any,
    ) -> dict[str, Any]:
        """The exact checkpoint THIS ATTEMPT is entitled to resume from.

        Three selections are wrong here, and each corrupts the run in a
        different way:

        * latest-by-thread -- adopts whatever the last writer left, which
          after a partial crashed attempt is a half-advanced state that no
          longer contains the interrupt.
        * operation-only -- matches descendants of a SUPERSEDED attempt
          (same operation, older fence), so a takeover would silently
          continue the dead worker's in-flight state.
        * a superseded attempt's descendant after a decision change --
          resuming those would apply the OLD decision.

        So: prefer a descendant written by this exact attempt (an in-process
        retry of the same attempt legitimately continues where it left off),
        identified by the provenance the attempt itself stamped into state.
        Otherwise restart from ``source_checkpoint_id`` -- the IMMUTABLE
        original human-interrupt checkpoint recorded when the operation was
        first created, which is the only checkpoint a takeover may adopt.
        """
        descendant = await self._attempt_descendant_config(
            checkpoint_service=checkpoint_service,
            ownership=ownership,
            thread_id=thread_id,
        )
        if descendant is not None:
            logger.info(
                "hitl_resume_continuing_own_attempt",
                operation_id=str(ownership.operation_id),
                attempt_id=str(ownership.attempt_id),
                checkpoint_id=descendant["configurable"].get("checkpoint_id"),
            )
            return descendant

        source_id = ownership.source_checkpoint_id
        if source_id and source_id != restored.checkpoint_id:
            # A takeover after a superseded attempt advanced the thread:
            # `restored` is the LATEST checkpoint, which is not ours. Pin
            # the operation's immutable interrupt checkpoint instead.
            logger.info(
                "hitl_resume_restarting_from_source_checkpoint",
                operation_id=str(ownership.operation_id),
                attempt_id=str(ownership.attempt_id),
                source_checkpoint_id=source_id,
                latest_checkpoint_id=restored.checkpoint_id,
            )
            config = dict(restored.config)
            configurable = dict(config.get("configurable") or {})
            configurable["checkpoint_id"] = source_id
            configurable.setdefault("thread_id", thread_id)
            config["configurable"] = configurable
            return config

        # A first, never-resumed attempt (fencing_token == 1) has no prior
        # ``__resume__`` write to replay, so it resumes the original interrupt
        # checkpoint directly and needs no isolating fork. Superseded attempts
        # (fencing_token > 1) must NOT reuse it: prior ``__resume__`` writes
        # can replay stale provenance, so they resume from their own fork.
        #
        # NOTE: LangGraph reports a fork's pending task WITHOUT its interrupt
        # payload (``tasks[].interrupts == ()``), but ``Command(resume=...)``
        # on the fork IS consumed and runs N13 -> N17. This is proven against
        # the real graph and PostgreSQL saver in
        # tests/modules/integration/test_p0b_checkpoint_fork_differential.py,
        # including the source_checkpoint_id == restored.checkpoint_id case.
        base: dict[str, Any] = restored.config
        if ownership.fencing_token == 1 and (
            not ownership.source_checkpoint_id
            or ownership.source_checkpoint_id == restored.checkpoint_id
        ):
            logger.info(
                "hitl_resume_first_attempt_original_interrupt",
                operation_id=str(ownership.operation_id),
                attempt_id=str(ownership.attempt_id),
                checkpoint_id=restored.checkpoint_id,
            )
            return base
        return await self._fork_for_attempt(
            graph_app=graph_app, base=base, ownership=ownership
        )

    @staticmethod
    async def _log_resume_snapshot(
        graph_app: Any, resume_config: dict[str, Any], review_id: UUID
    ) -> None:
        """Best-effort scheduler metadata of the checkpoint about to be resumed."""
        snapshot_reader = getattr(graph_app, "aget_state", None)
        if snapshot_reader is None:
            return
        try:
            snapshot = await snapshot_reader(resume_config)
            configurable = (getattr(snapshot, "config", None) or {}).get("configurable") or {}
            logger.info(
                "hitl_resume_snapshot_before",
                review_id=str(review_id),
                checkpoint_id=configurable.get("checkpoint_id"),
                thread_id=configurable.get("thread_id"),
                next_nodes=list(getattr(snapshot, "next", ()) or ()),
                tasks=[
                    {
                        "name": getattr(t, "name", None),
                        "interrupt_count": len(getattr(t, "interrupts", ()) or ()),
                    }
                    for t in (getattr(snapshot, "tasks", ()) or ())
                ],
            )
        except Exception:  # noqa: BLE001 - observability must not affect the resume
            logger.warning("hitl_resume_snapshot_unavailable", exc_info=True)

    async def _fork_for_attempt(
        self, *, graph_app: Any, base: dict[str, Any], ownership: Ownership
    ) -> dict[str, Any]:
        """Give this attempt its OWN checkpoint to resume from.

        LangGraph stores a `Command(resume=...)` payload as a `__resume__`
        write against the checkpoint being resumed, and a SECOND resume of
        that same checkpoint re-delivers the FIRST payload -- verified
        empirically against langgraph 1.2.10 + AsyncPostgresSaver.

        That is fatal for a takeover: the new attempt would run with the
        SUPERSEDED attempt's provenance, be fenced out at N17 (its fence is
        stale), fail, be retried, and be fenced out again -- a livelock in
        which the operation can never complete. Recovery is not optional
        here, so the payload must be the new attempt's own.

        Forking writes a CHILD of the interrupt checkpoint, so the original
        stays immutable (it remains the audit record of what the human saw
        and the only checkpoint takeovers restart from), while this attempt
        gets a lineage with no prior resume write. The fork carries the
        attempt's provenance, which is also what lets a later retry of THIS
        attempt recognise its own descendants.
        """
        aupdate_state = getattr(graph_app, "aupdate_state", None)
        if aupdate_state is None:
            return base
        try:
            fork = await aupdate_state(
                base, {"resume_provenance": ownership.as_graph_provenance()}
            )
        except Exception:  # noqa: BLE001
            # Fail open to the base checkpoint: for a FIRST attempt (no
            # prior resume write) that is still correct, and a takeover
            # that cannot fork is caught by the fence at N17 rather than
            # being allowed to write.
            logger.warning(
                "hitl_resume_attempt_fork_failed",
                operation_id=str(ownership.operation_id),
                attempt_id=str(ownership.attempt_id),
                exc_info=True,
            )
            return base
        # A fork is only usable if it actually came back as a config naming a
        # checkpoint. Anything else (None, a stub) is treated as "could not
        # fork" rather than trusted: passing it to ainvoke would resume the
        # WRONG thing, which is far worse than resuming the base checkpoint,
        # where a stale attempt is still stopped by the fence at N17.
        fork_checkpoint_id = (
            (fork.get("configurable") or {}).get("checkpoint_id")
            if isinstance(fork, dict)
            else None
        )
        if not fork_checkpoint_id:
            logger.warning(
                "hitl_resume_attempt_fork_unusable",
                operation_id=str(ownership.operation_id),
                attempt_id=str(ownership.attempt_id),
                returned=type(fork).__name__,
            )
            return base
        logger.info(
            "hitl_resume_attempt_forked",
            operation_id=str(ownership.operation_id),
            attempt_id=str(ownership.attempt_id),
            fencing_token=ownership.fencing_token,
            from_checkpoint_id=(base.get("configurable") or {}).get("checkpoint_id"),
            fork_checkpoint_id=fork_checkpoint_id,
        )
        forked: dict[str, Any] = fork
        return forked

    async def _attempt_descendant_config(
        self,
        *,
        checkpoint_service: CheckpointService,
        ownership: Ownership,
        thread_id: str,
    ) -> dict[str, Any] | None:
        """Newest checkpoint stamped with EXACTLY this attempt's provenance.

        All four fields must match. operation_id alone would match a
        superseded attempt; adding attempt_id/fencing_token/decision_revision
        makes "belongs to this attempt" unambiguous even when a takeover
        reuses the operation and even when the decision changed.
        """
        checkpointer = getattr(checkpoint_service, "checkpointer", None)
        alist = getattr(checkpointer, "alist", None)
        if alist is None:
            return None

        expected = ownership.as_graph_provenance()
        try:
            # alist yields newest-first, so the first match is the furthest
            # this attempt got.
            async for tup in alist(
                {"configurable": {"thread_id": thread_id}},
                limit=self._DESCENDANT_SCAN_LIMIT,
            ):
                values = (tup.checkpoint or {}).get("channel_values") or {}
                got = values.get("resume_provenance") or {}
                if not got:
                    continue
                if all(str(got.get(k)) == str(v) for k, v in expected.items()):
                    config = dict(tup.config)
                    configurable = dict(config.get("configurable") or {})
                    configurable["checkpoint_id"] = (tup.checkpoint or {}).get("id")
                    config["configurable"] = configurable
                    return config
        except Exception:  # noqa: BLE001 - selection falls back to the source
            logger.warning(
                "hitl_resume_descendant_scan_failed",
                operation_id=str(ownership.operation_id),
                exc_info=True,
            )
        return None

    async def _verified_terminal_checkpoint(
        self, *, graph_app: Any, config: dict[str, Any]
    ) -> str | None:
        """Checkpoint id of a VERIFIED graph END, or None.

        `ainvoke` returning normally is NOT evidence that the graph
        finished: it also returns when the run stopped at another interrupt,
        and a no-op resume of a stale checkpoint returns having executed
        nothing. The authority is LangGraph's own state: `next` empty means
        no task remains to run, i.e. END was reached.

        Returning None here is what keeps `graph.completed` truthful -- the
        caller refuses to report completion rather than emitting an event
        that recovery would later trust.
        """
        aget_state = getattr(graph_app, "aget_state", None)
        if aget_state is None:
            return None
        # Read the THREAD's latest state, not the pinned resume checkpoint:
        # the run advanced past it.
        configurable = dict(config.get("configurable") or {})
        configurable.pop("checkpoint_id", None)
        try:
            state = await aget_state({"configurable": configurable})
        except Exception:  # noqa: BLE001
            logger.warning("hitl_resume_terminal_state_unreadable", exc_info=True)
            return None
        if state is None:
            return None
        if getattr(state, "next", None):
            return None
        if getattr(state, "tasks", None):
            # Pending tasks (including an interrupt) mean the graph is still
            # mid-run even though `next` may be empty for this snapshot.
            return None
        return ((getattr(state, "config", None) or {}).get("configurable") or {}).get(
            "checkpoint_id"
        )


    async def execute(
        self,
        review_id: UUID,
        request: ResumeWorkflowRequest,
    ) -> ResumeWorkflowResponse:
        """
        Resume workflow with approval or rejection decision.

        Args:
            review_id: ID of the review item to resume
            request: Resume request with decision and feedback

        Returns:
            ResumeWorkflowResponse with status and message

        Raises:
            FinalDecisionNotAuthorized: no authenticated human decider (checked before ANY state is read)
            ValueError: If review item not found, not pending, or missing checkpoint
        """
        if not isinstance(request.decider, AuthorizedFinalDecider):
            raise FinalDecisionNotAuthorized("a final decision needs an authenticated human decider")
        start_time = time.perf_counter()
        decision = request.decision.value
        status = "unknown"

        try:
            # 1. Load review item
            review_item = await self.review_queue_repo.get_review_item(review_id)
            if not review_item:
                record_hitl_resume_error("not_found")
                raise ValueError(self._ERR_NOT_FOUND.format(review_id=review_id))

            # 1b. S5-02: per-project authority, BEFORE any status/replay/contradiction detail is disclosed.
            await self._require_project_approval(review_item, request.decider)

            # 2. Validate review item is in pending status
            if review_item.current_status not in AWAITING_DECISION_STATUSES:
                # Check if already processed (idempotency)
                if review_item.current_status in {ReviewStatus.APPROVED, ReviewStatus.REJECTED}:
                    stored_is_approval = review_item.current_status is ReviewStatus.APPROVED
                    if stored_is_approval != (request.decision is WorkflowDecision.APPROVE):
                        # Only the SAME decision is an idempotent replay. The opposite one
                        # changes nothing and must not be answered as if it had been applied.
                        record_hitl_resume_error("contradictory_decision")
                        raise ValueError(
                            self._ERR_CONTRADICTORY_DECISION.format(
                                review_id=review_id,
                                stored=review_item.current_status.value.lower(),
                                requested=request.decision.value,
                            )
                        )
                    status = "already_processed"
                    record_hitl_resume_attempt(decision, status)
                    duration = time.perf_counter() - start_time
                    record_hitl_resume_latency(decision, duration)
                    return ResumeWorkflowResponse(
                        review_id=review_id,
                        status=review_item.current_status.value,
                        message=self._ERR_ALREADY_PROCESSED.format(
                            review_id=review_id,
                            status=review_item.current_status.value
                        ),
                    )
                record_hitl_resume_error("not_pending")
                raise ValueError(
                    self._ERR_NOT_PENDING.format(
                        review_id=review_id,
                        status=review_item.current_status.value
                    )
                )

            # 3. Validate checkpoint tracking fields exist.
            # thread_id is the authoritative, hard-required resume key --
            # CheckpointService.load_checkpoint keys its query on thread_id
            # alone. checkpoint_id, when present, pins the exact interrupted
            # checkpoint (captured for real via LangGraph's own aget_state in
            # run_orchestration -- never fabricated); when absent it is NOT
            # fatal, since load_checkpoint falls back to the latest
            # checkpoint for the thread, which for a freshly-interrupted
            # thread IS the interrupt point (C2PRO P0b HITL resume hotfix).
            checkpoint_id = review_item.metadata.get("checkpoint_id")
            thread_id = review_item.metadata.get("thread_id")

            if not thread_id:
                record_hitl_checkpoint_load_error("missing_thread")
                record_hitl_resume_error("missing_thread")
                raise ValueError(self._ERR_MISSING_THREAD_ID.format(review_id=review_id))
            if not checkpoint_id:
                # #758: the thread-only fallback resolves "latest checkpoint on
                # this thread", which is only safe when the thread belonged to
                # ONE processing attempt.
                #
                # `document:{uuid}:analysis` is the pre-#758 DETERMINISTIC
                # SHARED thread: every attempt on that document wrote to it, so
                # latest-by-thread can resolve a superseded attempt's
                # checkpoint. Refuse rather than resume superseded evidence;
                # an operator can repair the row by pinning an exact
                # checkpoint id, which stays permitted below.
                #
                # Deliberately narrow. An authority-scoped thread is
                # attempt-pure, and a legacy UUID thread is the shape
                # production's pending reviews actually use (they carry no
                # checkpoint id and resume only through this fallback) -- both
                # keep working untouched.
                if is_legacy_shared_analysis_thread(thread_id):
                    record_hitl_checkpoint_load_error("shared_lineage_without_checkpoint")
                    record_hitl_resume_error("shared_lineage_without_checkpoint")
                    raise ValueError(
                        self._ERR_SHARED_LINEAGE_NO_CHECKPOINT.format(
                            review_id=review_id, thread_id=thread_id
                        )
                    )
                logger.warning(
                    "resuming_without_explicit_checkpoint_id",
                    review_id=str(review_id),
                    thread_id=thread_id,
                )

            # 4. Load checkpoint from PostgreSQL (TASK-BCK-031)
            logger.info(
                "loading_checkpoint",
                review_id=str(review_id),
                thread_id=thread_id,
                checkpoint_id=checkpoint_id,
            )

            checkpoint_service = self._get_checkpoint_service()
            restored = await checkpoint_service.restore_checkpoint(
                thread_id=thread_id,
                checkpoint_id=checkpoint_id,
            )

            if not restored:
                record_hitl_checkpoint_load_error("checkpoint_not_found")
                record_hitl_resume_error("checkpoint_not_found")
                record_hitl_checkpoint_load_error("not_found")
                raise ValueError(self._ERR_CHECKPOINT_NOT_FOUND.format(thread_id=thread_id))

            # `restored` carries the checkpointer's OWN config (thread_id +
            # checkpoint_ns + checkpoint_id), the authoritative resume
            # identity -- never rebuild one from thread_id alone (see
            # CheckpointRestore). WHICH checkpoint this attempt may resume
            # from is decided later by _attempt_resume_config, once
            # ownership is known.

            # 5. Extract state purely for observability/audit. The graph
            # itself resumes from the checkpoint LangGraph already holds; we
            # deliberately do NOT push a whole rebuilt state back into it.
            restored_state = checkpoint_service.extract_state(restored.checkpoint)

            logger.info(
                "resume_prepared",
                review_id=str(review_id),
                decision=request.decision.value,
                checkpoint_id=restored.checkpoint_id,
                feedback_length=len(request.feedback),
                restored_state_keys=sorted(restored_state.keys()),
            )

            # 6. Acquire FENCED V3 ownership (sections 2-4).
            #
            # Decided from durable state, never from a lease alone: a worker
            # can die AFTER N17 committed but BEFORE finalization, so
            # "expired" must never be read as "the graph never ran". Every
            # attempt carries a monotonic fencing token that each durable
            # writer re-verifies inside its own transaction, so a worker
            # that lost its lease may keep computing but can never persist.
            row_id = self._row_id_for(review_item, review_id)
            tenant_id = self._tenant_id_for(review_item)
            document_id = self._document_id_for(review_item, {})
            project_id = self._project_id_for(review_item)

            # C2PRO #714: refuse a decision on a review whose exact candidate
            # is not bound yet (both decisions), or an approval of a stale /
            # substituted candidate -- BEFORE any resume operation exists, so
            # no graph runs and no failure is recorded against the review.
            await self._require_trust_ready(
                tenant_id=tenant_id,
                row_id=row_id,
                document_id=document_id,
                approve=request.decision == WorkflowDecision.APPROVE,
            )

            # JV1-A15: never acquire a fenced resume operation while any
            # original N4 section remains uncovered. Rejection remains allowed.
            require_n4_coverage_ready(
                review_item, approve=request.decision is WorkflowDecision.APPROVE
            )

            # S5-04: under enforce, an approval of a candidate-bound analysis review needs a CURRENT, clean
            # reconciliation of the finding decisions. Refused here -- BEFORE any resume operation exists.
            authority = await self._require_reconciled_approval(review_item, request, row_id)

            ownership, phase, refusal = await acquire(
                review_row_id=row_id,
                tenant_id=tenant_id,
                project_id=project_id,
                document_id=document_id,
                thread_id=thread_id,
                source_checkpoint_id=restored.checkpoint_id,
                decision=request.decision.value,
                feedback=request.feedback,
                reviewer=request.approved_by,
                authority=authority.to_json() if authority else None,
                lease_seconds=self._lease_seconds,
                session_factory=self._claim_session_factory,
            )

            status_message = (
                "resumed" if request.decision == WorkflowDecision.APPROVE else "rejected"
            )

            if ownership is None:
                # The reason is the only thing that distinguishes "someone
                # else is working on it" from "this needs a human", so it is
                # logged rather than collapsed into the HTTP message.
                logger.info(
                    "hitl_resume_not_acquired",
                    review_id=str(review_id),
                    phase=phase.value if phase is not None else None,
                    reason=refusal,
                )
                if (phase is Phase.FINALIZED_APPROVED and request.decision is WorkflowDecision.REJECT) or (
                    phase is Phase.FINALIZED_REJECTED and request.decision is WorkflowDecision.APPROVE
                ):
                    # A replay repeats the SAME decision. The opposite one is a contradiction: it
                    # changes nothing, and it must not be answered as if it had been applied
                    # ("rejected (already completed)" for a review that is approved).
                    record_hitl_resume_error("contradictory_decision")
                    raise ValueError(
                        self._ERR_CONTRADICTORY_DECISION.format(
                            review_id=review_id,
                            stored="approved" if phase is Phase.FINALIZED_APPROVED else "rejected",
                            requested=request.decision.value,
                        )
                    )
                if phase in {Phase.FINALIZED_APPROVED, Phase.FINALIZED_REJECTED}:
                    # Everything durable already landed (e.g. the process
                    # died after finalization but before the HTTP response).
                    # Idempotent replay: touch nothing, report the outcome.
                    record_hitl_resume_attempt(decision, "already_completed")
                    record_hitl_resume_latency(decision, time.perf_counter() - start_time)
                    return ResumeWorkflowResponse(
                        review_id=review_id,
                        status=status_message,
                        message=(
                            f"Workflow {status_message} (already completed; "
                            "idempotent replay)."
                        ),
                    )
                if phase is Phase.OPERATOR_REQUIRED:
                    record_hitl_resume_error("operator_required")
                    raise ValueError(self._ERR_OPERATOR_REQUIRED.format(review_id=review_id))
                if refusal in self._LINEAGE_REFUSALS:
                    # FAIL CLOSED. Nothing was resumed, no decision was
                    # recorded, and no graph ran: the lineage this request
                    # restored a checkpoint from is not the one the review
                    # names any more.
                    record_hitl_resume_error("lineage_superseded")
                    raise ValueError(
                        self._ERR_LINEAGE_SUPERSEDED.format(
                            review_id=review_id, thread_id=thread_id, reason=refusal
                        )
                    )
                record_hitl_resume_error("already_claimed")
                raise ValueError(self._ERR_ALREADY_CLAIMED.format(review_id=review_id))

            return await self._execute_owned(
                ownership=ownership, review_item=review_item, review_id=review_id,
                request=request, thread_id=thread_id, checkpoint_service=checkpoint_service,
                restored=restored, start_time=start_time, document_id=document_id,
            )
        except ValueError:
            duration = time.perf_counter() - start_time
            record_hitl_resume_latency(decision, duration)
            raise

    async def recover(self, expected: ResumeRecoveryRequest) -> RecoveryOutcome:
        """Complete a durable human decision, never create or revise one."""
        if getattr(self.review_queue_repo, "tenant_id", None) != expected.tenant_id:
            return RecoveryOutcome.NOT_VISIBLE
        claim = await acquire_for_reconciliation(
            expected, lease_seconds=self._lease_seconds,
            session_factory=self._claim_session_factory,
        )
        if claim.outcome is not RecoveryOutcome.ACQUIRED:
            return claim.outcome
        assert claim.ownership is not None and claim.review is not None
        assert claim.feedback is not None and claim.thread_id is not None
        await self._execute_owned(
            ownership=claim.ownership, review_item=claim.review,
            review_id=expected.review_row_id,
            request=ResumeWorkflowRequest(
                WorkflowDecision(claim.ownership.decision), claim.feedback, claim.reviewer,
            ),
            thread_id=claim.thread_id, checkpoint_service=self._get_checkpoint_service(),
            start_time=time.perf_counter(), document_id=claim.ownership.document_id,
        )
        return RecoveryOutcome.RECOVERED

    async def _execute_owned(
        self, *, ownership: Ownership, review_item: ReviewItem, review_id: UUID,
        request: ResumeWorkflowRequest, thread_id: str, checkpoint_service: Any,
        start_time: float, document_id: UUID | None, restored: Any = None,
    ) -> ResumeWorkflowResponse:
        """The shared V3 executor, entered only AFTER acquisition commits."""
        phase = ownership.phase
        row_id, tenant_id = ownership.review_row_id, ownership.tenant_id
        decision = request.decision.value
        status_message = "resumed" if request.decision == WorkflowDecision.APPROVE else "rejected"
        resumed_state: dict[str, Any] = {}
        terminal_checkpoint_id: str | None = None
        correction: FinalizedCorrection | None = None
        graph_completion: GraphCompletedMarker | None = None
        trusted_commits: list[Any] = []
        heartbeat_task = asyncio.create_task(self._heartbeat_loop(ownership))
        try:
            if restored is None and phase is not Phase.GRAPH_COMPLETED:
                restored = await checkpoint_service.restore_checkpoint(
                    thread_id=thread_id, checkpoint_id=ownership.source_checkpoint_id,
                )
                if restored is None:
                    raise ValueError(self._ERR_CHECKPOINT_NOT_FOUND.format(thread_id=thread_id))
            if phase is Phase.GRAPH_COMPLETED:
                # Durable evidence says this operation already reached a
                # verified terminal checkpoint. Finalize only -- replaying
                # the graph here is the post-N17 split brain. Reuse the exact
                # already-committed event identity, but DO NOT project it yet:
                # ADR-026 forbids trusted Health before finalization commits.
                graph_completion = await get_graph_completed_marker(
                    ownership=ownership,
                    session_factory=self._claim_session_factory,
                )
                if graph_completion is None:
                    raise RuntimeError(
                        "GRAPH_COMPLETED operation is missing its durable "
                        "graph.completed event; refusing projection/finalization"
                    )
                logger.warning(
                    "hitl_resume_recovering_at_graph_completed",
                    review_id=str(review_id),
                    operation_id=str(ownership.operation_id),
                    graph_completed_event_id=str(graph_completion.event_id),
                )
            else:
                if request.decision == WorkflowDecision.APPROVE:
                    # C2PRO #714: refuse a stale/substituted approval before
                    # N17 can persist anything that feeds trusted state.
                    await verify_trust_binding(
                        tenant_id=tenant_id,
                        review_row_id=row_id,
                        document_id=document_id,
                        approved=True,
                        session_factory=self._claim_session_factory,
                    )
                # 7. Resume the checkpoint this ATTEMPT is entitled to.
                #
                # A takeover restarts from the IMMUTABLE original
                # human-interrupt checkpoint; it must never adopt a
                # superseded attempt's descendants (section 5).
                graph_app = self._get_graph_app()
                resume_config = await self._attempt_resume_config(
                    checkpoint_service=checkpoint_service,
                    graph_app=graph_app,
                    ownership=ownership,
                    thread_id=thread_id,
                    restored=restored,
                )
                logger.info(
                    "resuming_workflow",
                    review_id=str(review_id),
                    thread_id=thread_id,
                    checkpoint_id=restored.checkpoint_id,
                    decision=decision,
                    operation_id=str(ownership.operation_id),
                    attempt_id=str(ownership.attempt_id),
                    fencing_token=ownership.fencing_token,
                )

                # Observe the exact resumable task, not just the checkpoint
                # existence. Log only scheduler metadata, never state values.
                # Diagnostic only: it must never fail (or fence out) a resume.
                await self._log_resume_snapshot(graph_app, resume_config, review_id)

                # Command(resume=...) is the supported interrupt-resume
                # primitive for langgraph 1.2.10 (verified empirically).
                # The attempt's provenance rides along so every
                # descendant checkpoint, and N17's own write, belong to
                # exactly this attempt.
                # Graph state may contain original document text. Never export it to tracing.
                with tracing_context(enabled=False, parent=False):
                    resumed_state = await graph_app.ainvoke(
                        Command(
                            resume={
                                "decision": request.decision.value,
                                "feedback": request.feedback,
                                "resume_provenance": ownership.as_graph_provenance(),
                            }
                        ),
                        resume_config,
                    )

                if self._fault is not None:
                    await self._fault("after_graph_before_terminal_marker")

                # A resume that did not consume the interrupt did not
                # advance: LangGraph reports that by returning another
                # __interrupt__ rather than raising, and a wrong/stale
                # checkpoint silently returns having run nothing.
                self._assert_interrupt_consumed(
                    resumed_state, review_id=review_id, thread_id=thread_id
                )
                if request.decision == WorkflowDecision.APPROVE:
                    self._assert_downstream_completed(
                        resumed_state, review_id=review_id, thread_id=thread_id
                    )

                # 9. Terminal marker -- ONLY after a verified graph END.
                terminal_checkpoint_id = await self._verified_terminal_checkpoint(
                    graph_app=graph_app, config=resume_config
                )
                if request.decision == WorkflowDecision.APPROVE:
                    if terminal_checkpoint_id is None:
                        raise RuntimeError(
                            self._ERR_NOT_TERMINAL.format(
                                review_id=review_id, thread_id=thread_id
                            )
                        )
                    graph_completion = await mark_graph_completed(
                        ownership=ownership,
                        terminal_checkpoint_id=terminal_checkpoint_id,
                        document_id=str(document_id) if document_id else None,
                        session_factory=self._claim_session_factory,
                    )
                    if graph_completion is None:
                        raise RuntimeError(
                            "verified terminal graph did not persist its "
                            "graph.completed marker"
                        )

                if self._fault is not None:
                    await self._fault("after_terminal_marker_before_finalize")

                logger.info(
                    "workflow_resumed",
                    review_id=str(review_id),
                    thread_id=thread_id,
                    status=status_message,
                    analysis_id=(resumed_state or {}).get("analysis_id"),
                    terminal_checkpoint_id=terminal_checkpoint_id,
                )

            # 10. Finalize: review + document + operation, ONE fenced
            # transaction. A clean success now means every durable state
            # exists -- the old best-effort document update could report
            # success while Health stayed unavailable.
            correction = await finalize_v3(
                ownership=ownership,
                review_row_id=row_id,
                approved=request.decision == WorkflowDecision.APPROVE,
                approved_by=request.approved_by,
                feedback=request.feedback,
                document_id=document_id,
                review_item_id=review_item.item_id,
                session_factory=self._claim_session_factory,
                fault=self._fault,
                trusted_commits_out=trusted_commits,
            )

        except Exception as e:
            logger.error(
                "workflow_resumption_failed",
                review_id=str(review_id),
                thread_id=thread_id,
                error=str(e),
                exc_info=True,
            )
            record_hitl_resume_error("workflow_error")
            record_hitl_workflow_resume_error(decision)
            # The decision is NOT recorded on failure. Releasing the
            # attempt never destroys durable evidence: a recorded
            # N17_DURABLE/GRAPH_COMPLETED phase survives, so a retry
            # finalizes instead of replaying N17.
            await record_failure(
                ownership=ownership,
                error=str(e),
                session_factory=self._claim_session_factory,
            )
            raise
        finally:
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task

        # #795 / ADR-026: graph.completed becomes Health-visible only AFTER
        # finalize_v3 committed the human trust decision. Recovery reuses the
        # original durable event id; it never invents a new completion event.
        if (
            request.decision == WorkflowDecision.APPROVE
            and graph_completion is not None
        ):
            self._enqueue_graph_completed_snapshot(graph_completion, tenant_id)

        # C2PRO #649: the decision's hitl.correction committed WITH the
        # finalization; only its snapshot projection is triggered here,
        # after commit, and only by the call that actually finalized --
        # a replay returns above and never reaches this line.
        if correction is not None:
            self._enqueue_correction_snapshot(correction, tenant_id)
        # C2PRO #714: the exact reviewed candidate became TRUSTED inside the
        # finalization; only now may the canonical ProjectGraph see it. Same
        # once-only guarantee as the correction above.
        for commit in trusted_commits:
            await self._enqueue_trusted_project_graph(commit)
            if request.decision == WorkflowDecision.APPROVE:
                from src.coherence.application.approved_evaluation import enqueue_after_approval

                await enqueue_after_approval(commit.project_id, commit.tenant_id, commit.binding.artifact_id)
                from src.health.application.approved_revision_assessment import (
                    enqueue_after_approval as enqueue_health_after_approval,
                )

                await enqueue_health_after_approval(
                    commit.project_id, commit.tenant_id, commit.binding.artifact_id
                )

        # Record success metrics + audit event
        duration = time.perf_counter() - start_time
        record_hitl_resume_attempt(decision, status_message)
        record_hitl_resume_latency(decision, duration)

        logger.info(
            "hitl_decision_recorded",
            review_id=str(review_id),
            thread_id=thread_id,
            decision=decision,
            status=status_message,
            latency_seconds=round(duration, 4),
            feedback_length=len(request.feedback),
        )

        return ResumeWorkflowResponse(
            review_id=review_id,
            status=status_message,
            message=f"Workflow {status_message} with feedback: {request.feedback[:100]}",
        )
