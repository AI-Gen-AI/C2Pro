"""
C2PRO ISSUE #714 -- TRUSTED-STATE COMMIT ("persisted != trusted").

A HITL-gated analysis is persisted as a PROPOSED candidate bound to its
review. It must not reach the canonical artifact set (the only input of the
canonical ProjectGraph / Health) until the EXACT reviewed candidate (id +
version + digest) is approved through the real route:

    POST /hitl/queue/{id}/approve -> ResumeWorkflowUseCase -> finalize_v3
                                  -> trusted commit -> ProjectGraph enqueue

Adversarial matrix:
  A pending proposal cannot commit       D duplicate approve stays exactly-once
  B reject cannot commit                 E correction commits only Vn+1
  C approve commits once                 F stale/superseded approval fails closed

Everything runs against REAL PostgreSQL, a REAL AsyncPostgresSaver and the
REAL production graph nodes (the #646 / #649 harness).
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.adapters.persistence.document_artifact_repository import (
    SqlAlchemyDocumentArtifactRepository,
)
from src.analysis.adapters.persistence.models import Alert, Analysis, DocumentArtifactORM
from src.analysis.application import document_artifact_completion
from src.analysis.domain.contracts import DocumentArtifact, RiskItem
from src.analysis.domain.trust import (
    REVIEW_BINDING_KEY,
    CandidateBinding,
    StaleCandidateError,
)
from src.coherence.adapters.persistence.models import CoherenceResultORM
from src.core.auth.models import Tenant, User
from src.core.tasks import materialization_tasks, project_graph_tasks
from src.modules.hitl.adapters.persistence.models import ReviewItemORM
from src.modules.hitl.application.finding_review_authorization import FindingDecisionSubmission
from src.modules.hitl.application.record_finding_decision_use_case import (
    RecordFindingDecisionUseCase,
)
from src.modules.hitl.application.review_findings_view import ReviewFindingsViewService
from src.modules.hitl.domain.entities import ReviewStatus
from src.modules.hitl.domain.finding_decision import FindingDecisionAction
from src.temporal.application import project_snapshot_trigger
from src.wbs.adapters.persistence.models import WBSNodeORM
from tests.modules.integration.hitl_actor import persisted_reviewer
from tests.modules.integration.test_issue649_hitl_audit_idempotency import (
    _post_approve,
    _post_reject,
    request_sessions,  # noqa: F401 - pytest fixture
)
from tests.modules.integration.test_p0b_crash_safe_resume_recovery import (
    _FIXTURE_CLAUSE,
    _arrange,
    _reload,
    independent_sessions,  # noqa: F401 - pytest fixture
    real_saver,  # noqa: F401 - pytest fixture
)

pytestmark = pytest.mark.asyncio


# ── harness ──────────────────────────────────────────────────────────────────


@pytest.fixture
def graph_enqueues(monkeypatch) -> list[tuple[UUID, UUID]]:
    """Every canonical ProjectGraph enqueue, from ANY emitter."""
    calls: list[tuple[UUID, UUID]] = []

    async def _record(*, project_id: UUID, tenant_id: UUID, **_: Any) -> None:
        calls.append((UUID(str(project_id)), UUID(str(tenant_id))))

    monkeypatch.setattr(project_graph_tasks, "enqueue_project_graph", _record)
    monkeypatch.setattr(document_artifact_completion, "enqueue_project_graph", _record)
    monkeypatch.setattr(
        project_snapshot_trigger, "enqueue_project_snapshot", lambda **_: None
    )
    return calls


@pytest.fixture
def completion_sessions(monkeypatch, independent_sessions):  # noqa: F811
    """Drive the REAL completion hook on the test database."""
    maker_holder: dict[str, Any] = {"sessions": independent_sessions}

    @asynccontextmanager
    async def _raw_session():
        # The hook issues its own SET LOCAL app.current_tenant; the factory
        # needs a tenant for set_config, which the hook overrides.
        async with independent_sessions(maker_holder["tenant"]) as session:
            yield session

    async def _no_init() -> None:
        return None

    monkeypatch.setattr(document_artifact_completion, "get_raw_session", _raw_session)
    monkeypatch.setattr(document_artifact_completion, "init_db", _no_init)
    return maker_holder


_CATEGORIES = ("LEGAL", "TECHNICAL", "SCOPE", "BUDGET", "TIME", "QUALITY")


def _risks(title: str, level: str = "HIGH") -> list[dict[str, str]]:
    """Impact-bearing risks across all six categories, so the canonical
    evaluator produces a real score; the first risk carries ``title``."""
    return [
        {
            "title": title if i == 0 else f"{title}:{category}",
            "description": "d",
            "category": category,
            "impact": level,
            "likelihood": level,
            "source_quote": _FIXTURE_CLAUSE,
            "source_quote_status": "VERIFIED",
        }
        for i, category in enumerate(_CATEGORIES)
    ]


async def _expected_projection(project_id: UUID, tenant_id: UUID, artifacts) -> float | None:
    from src.analysis.adapters.graph.project_graph import evaluate_artifact_set

    result = await evaluate_artifact_set(
        artifacts, project_id=project_id, tenant_id=tenant_id, llm_on=False
    )
    return result.summary.overall_score


def _final_state(arranged: Any, tenant_id: UUID, *, gated: bool, title: str) -> dict[str, Any]:
    return {
        "project_id": str(arranged.project_id),
        "tenant_id": str(tenant_id),
        "document_id": str(arranged.document_id),
        "thread_id": f"document:{arranged.document_id}:analysis",
        "doc_type": "contract",
        "document_text": _FIXTURE_CLAUSE,
        "human_approval_required": gated,
        "extracted_risks": _risks(title),
        "extracted_wbs": [],
        "coherence_score": 60.0,
        "coherence_score_version": "coherence-v1",
    }


async def _propose(
    completion_sessions,
    arranged,
    tenant_id,
    *,
    title="AI risk",
    risks: list[dict[str, str]] | None = None,
    state: dict[str, Any] | None = None,
) -> None:
    completion_sessions["tenant"] = tenant_id
    if state is None:
        state = _final_state(arranged, tenant_id, gated=True, title=title)
    if risks is not None:
        state["extracted_risks"] = risks
    # The completion hook receives the graph's actual immutable revision in
    # production. This direct-hook test must supply the same persisted identity,
    # rather than binding an unversioned candidate to a versioned review.
    async with completion_sessions["sessions"](tenant_id) as session:
        revision_id = (await session.execute(
            text("SELECT revision_id FROM document_processing_operations WHERE document_id = :d"),
            {"d": arranged.document_id},
        )).scalar_one()
    assert revision_id is not None
    state["document_revision_id"] = str(revision_id)
    await document_artifact_completion._persist_artifact(
        state
    )

    # This suite shortcuts a full re-analysis by calling the completion hook
    # directly. Production reaches that hook only after a real graph run has
    # produced an exact checkpoint. #758 correctly rejects a shared legacy
    # thread without one, so mirror production's binding for any successor
    # review opened by the shortcut.
    async with completion_sessions["sessions"](tenant_id) as session:
        reviews = list(
            (
                await session.execute(
                    select(ReviewItemORM)
                    .where(ReviewItemORM.document_id == arranged.document_id)
                    .order_by(ReviewItemORM.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        pending = next(
            (
                row
                for row in reviews
                if row.current_status
                in {
                    ReviewStatus.PENDING_REVIEW_REQUIRED,
                    ReviewStatus.PENDING_REVIEW_CONDITIONAL,
                    ReviewStatus.ESCALATED,
                }
            ),
            None,
        )
        assert pending is not None
        if pending.checkpoint_id is None:
            pending.checkpoint_id = arranged.checkpoint_id
        # The direct completion-hook shortcut opens a successor review without
        # running the processing-worker lineage binder. Reproduce that
        # production binding against the actual current operation, or the
        # candidate rightly fails the exact generation/fence reader.
        authority = (await session.execute(
            text(
                "SELECT generation, fencing_token "
                "FROM document_processing_operations WHERE document_id = :d"
            ),
            {"d": arranged.document_id},
        )).one()
        pending.lineage_generation = authority.generation
        pending.lineage_fencing_token = authority.fencing_token

    await _confirm_current_synthetic_review(
        completion_sessions["sessions"], tenant_id, arranged.document_id
    )


async def _confirm_current_synthetic_review(sessions, tenant_id, document_id) -> None:
    """Use the real ledger after each new synthetic candidate, including Vn+1."""
    actor = persisted_reviewer()
    assert actor is not None, "a persisted reviewer is required for governed test setup"
    async with sessions(tenant_id) as session:
        review = (
            await session.execute(
                select(ReviewItemORM)
                .where(ReviewItemORM.document_id == document_id)
                .order_by(ReviewItemORM.created_at.desc())
            )
        ).scalars().all()
        current = next(
            (
                row for row in review
                if row.current_status in {
                    ReviewStatus.PENDING_REVIEW_REQUIRED,
                    ReviewStatus.PENDING_REVIEW_CONDITIONAL,
                    ReviewStatus.ESCALATED,
                }
            ),
            None,
        )
        assert current is not None
        view = await ReviewFindingsViewService(session).execute(
            tenant_id=tenant_id, user=actor, review_row_id=current.id,
        )
        # This is a synthetic pre-decision for mechanics tests, NOT user data
        # or approval of the whole project. The signed ledger is real.
        for offset, finding in enumerate(view.findings):
            await RecordFindingDecisionUseCase(session).execute(
                tenant_id=tenant_id, user=actor, review_row_id=current.id,
                submission=FindingDecisionSubmission(
                    artifact_id=view.artifact_id,
                    artifact_version=view.artifact_version,
                    artifact_hash=view.artifact_hash,
                    document_revision_id=view.document_revision_id,
                    generation=view.generation,
                    fencing_token=view.fencing_token,
                    source_item_id=finding.source_item_id,
                    ordinal=finding.ordinal,
                    action=FindingDecisionAction.CONFIRMED,
                    expected_ledger_revision=view.ledger_revision + offset,
                    idempotency_key=f"p714-fixture-{current.id}-{view.artifact_version}-{offset}",
                ),
            )


async def _rows(sessions, tenant_id: UUID, document_id: UUID) -> list[DocumentArtifactORM]:
    async with sessions(tenant_id) as s:
        return list(
            (
                await s.execute(
                    select(DocumentArtifactORM)
                    .where(DocumentArtifactORM.document_id == document_id)
                    .order_by(DocumentArtifactORM.artifact_version)
                )
            )
            .scalars()
            .all()
        )


async def _canonical(sessions, tenant_id: UUID, project_id: UUID) -> list[DocumentArtifact]:
    async with sessions(tenant_id) as s:
        return await SqlAlchemyDocumentArtifactRepository(s).list_trusted_for_project(
            project_id=project_id, tenant_id=tenant_id
        )


async def _binding(db: AsyncSession, review_row_id: UUID) -> CandidateBinding | None:
    review = await _reload(db, ReviewItemORM, review_row_id)
    return CandidateBinding.from_json((review.review_metadata or {}).get(REVIEW_BINDING_KEY))


async def _seed_trusted(sessions, arranged, tenant_id: UUID, title: str) -> None:
    async with sessions(tenant_id) as s:
        await SqlAlchemyDocumentArtifactRepository(s).save(
            DocumentArtifact(
                document_id=str(arranged.document_id),
                doc_type="contract",
                extracted_risks=[RiskItem(title=title, description="d")],
            ),
            project_id=arranged.project_id,
            tenant_id=tenant_id,
        )


async def _commit_in(sessions, tenant_id: UUID, binding: CandidateBinding) -> Any:
    async with sessions(tenant_id) as s:
        return await SqlAlchemyDocumentArtifactRepository(s).commit_candidate(
            binding, tenant_id=tenant_id
        )


async def _reject_in(sessions, tenant_id: UUID, binding: CandidateBinding) -> Any:
    async with sessions(tenant_id) as s:
        return await SqlAlchemyDocumentArtifactRepository(s).reject_candidate(
            binding, tenant_id=tenant_id
        )


def _titles(artifacts: list[DocumentArtifact]) -> list[str]:
    return [a.extracted_risks[0].title for a in artifacts if a.extracted_risks]


# ── 1 / A: a pending proposal persists but is never canonical ────────────────


async def test_a_pending_candidate_persists_but_cannot_commit(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)

    await _propose(completion_sessions, arranged, tenant.id)

    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.trust_state, r.artifact_version) for r in rows] == [("proposed", 1)]
    assert rows[0].artifact_hash
    assert len(rows[0].artifact_hash) == 64
    assert rows[0].scoring == {"coherence_score": 60.0, "score_version": "coherence-v1"}
    binding = await _binding(db, arranged.review_row_id)
    assert binding == CandidateBinding(
        rows[0].artifact_id, arranged.document_id, 1, rows[0].artifact_hash
    )
    assert await _canonical(independent_sessions, tenant.id, arranged.project_id) == []
    assert graph_enqueues == [], "a PROPOSED candidate must never reach ProjectGraph"

    # Substituted content under the same id/version cannot be committed.
    forged = CandidateBinding(binding.artifact_id, binding.document_id, 1, "0" * 64)
    with pytest.raises(StaleCandidateError):
        await _commit_in(independent_sessions, tenant.id, forged)
    assert await _canonical(independent_sessions, tenant.id, arranged.project_id) == []


# ── 2 / B: reject keeps the prior trusted state authoritative ────────────────


async def test_b_reject_cannot_commit_and_keeps_prior_trusted_state(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _seed_trusted(independent_sessions, arranged, tenant.id, "Prior trusted risk")
    await _propose(completion_sessions, arranged, tenant.id, title="Proposed risk")

    response = await _post_reject(
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )

    assert response.current_status == ReviewStatus.REJECTED
    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.artifact_version, r.trust_state) for r in rows] == [
        (1, "trusted"),
        (2, "rejected"),
    ], "the rejected candidate stays as immutable audit evidence"
    canonical = await _canonical(independent_sessions, tenant.id, arranged.project_id)
    assert _titles(canonical) == ["Prior trusted risk"]
    assert graph_enqueues == []

    rejected = CandidateBinding(
        rows[1].artifact_id, arranged.document_id, 2, rows[1].artifact_hash
    )
    with pytest.raises(StaleCandidateError):
        await _commit_in(independent_sessions, tenant.id, rejected)


# ── 3 / C + D: approve commits exactly the candidate, exactly once ───────────


async def test_c_approve_commits_exact_candidate_and_enqueues_once(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _seed_trusted(independent_sessions, arranged, tenant.id, "Prior trusted risk")
    await _propose(completion_sessions, arranged, tenant.id, title="Reviewed risk")

    response = await _post_approve(
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )

    assert response.current_status == ReviewStatus.APPROVED
    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.artifact_version, r.trust_state, r.lifecycle_status) for r in rows] == [
        (1, "trusted", "superseded"),
        (2, "trusted", "active"),
    ]
    canonical = await _canonical(independent_sessions, tenant.id, arranged.project_id)
    assert _titles(canonical) == ["Reviewed risk"]
    assert graph_enqueues == [(arranged.project_id, tenant.id)]


async def test_d_duplicate_and_concurrent_approve_commit_once(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id)

    def approve() -> Any:
        return _post_approve(
            request_sessions, tenant.id, arranged.review_item_id,
            saver=saver, app=arranged.app, sessions=independent_sessions,
        )

    await asyncio.gather(*[approve() for _ in range(3)], return_exceptions=True)
    for _ in range(2):  # double click after the decision committed
        await approve()

    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.trust_state, r.lifecycle_status) for r in rows] == [("trusted", "active")]
    assert graph_enqueues == [(arranged.project_id, tenant.id)], (
        f"exactly one canonical commit/enqueue, got {graph_enqueues}"
    )
    # A re-delivered commit of the same exact candidate is a no-op.
    binding = await _binding(db, arranged.review_row_id)
    async with independent_sessions(tenant.id) as s:
        again = await SqlAlchemyDocumentArtifactRepository(s).commit_candidate(
            binding, tenant_id=tenant.id
        )
    assert again.outcome.value == "already_trusted"


# ── 5 / E: correction supersedes Vn; approval binds and commits Vn+1 ─────────


async def test_e_corrected_proposal_commits_only_corrected_version(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id, title="AI wrong risk")
    original = await _binding(db, arranged.review_row_id)

    async with independent_sessions(tenant.id) as s:
        corrected = await SqlAlchemyDocumentArtifactRepository(s).propose_correction(
            original,
            DocumentArtifact(
                document_id=str(arranged.document_id),
                doc_type="contract",
                extracted_risks=[RiskItem(
                    title="Human corrected risk", description="d",
                    source_quote=_FIXTURE_CLAUSE, source_quote_status="VERIFIED",
                )],
            ),
            tenant_id=tenant.id,
            review_row_id=arranged.review_row_id,
        )

    assert corrected.artifact_version == original.artifact_version + 1
    assert await _binding(db, arranged.review_row_id) == corrected
    # Vn can never be committed once superseded.
    with pytest.raises(StaleCandidateError):
        await _commit_in(independent_sessions, tenant.id, original)
    assert await _canonical(independent_sessions, tenant.id, arranged.project_id) == []
    await _confirm_current_synthetic_review(
        independent_sessions, tenant.id, arranged.document_id
    )

    await _post_approve(
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )

    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.artifact_version, r.trust_state) for r in rows] == [
        (1, "superseded"),
        (2, "trusted"),
    ]
    canonical = await _canonical(independent_sessions, tenant.id, arranged.project_id)
    assert _titles(canonical) == ["Human corrected risk"]
    assert graph_enqueues == [(arranged.project_id, tenant.id)]


async def test_corrected_v2_risks_replace_stale_v1_resume_state_in_analysis_and_alerts(
    real_saver,
    independent_sessions,
    request_sessions,
    completion_sessions,
    graph_enqueues,
    monkeypatch,
    db: AsyncSession,
    test_user: User,
) -> None:
    """A corrected, approved candidate alone authorizes resume materialization.

    The production change this catches is using ``from_state`` after V2's
    exact binding is committed: that would resurrect the three V1 findings
    (including the dismissed one) in the persisted analysis and RISK alerts.
    """
    from tests.modules.integration import test_p0b_crash_safe_resume_recovery as p0b

    v1_risks = _risks("V1 dismissed risk")[:3]
    v2_risks = [
        RiskItem(title="V2 retained risk A", description="approved A",
                 source_quote=_FIXTURE_CLAUSE, source_quote_status="VERIFIED"),
        RiskItem(title="V2 retained risk B", description="approved B",
                 source_quote=_FIXTURE_CLAUSE, source_quote_status="VERIFIED"),
    ]
    initial_state = p0b._initial_state
    monkeypatch.setattr(
        p0b,
        "_initial_state",
        lambda *args, **kwargs: {
            **initial_state(*args, **kwargs),
            "extracted_risks": v1_risks,
        },
    )

    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(
        completion_sessions, arranged, tenant.id, risks=v1_risks
    )
    v1 = await _binding(db, arranged.review_row_id)
    assert v1 is not None

    async with independent_sessions(tenant.id) as session:
        v2 = await SqlAlchemyDocumentArtifactRepository(session).propose_correction(
            v1,
            DocumentArtifact(
                document_id=str(arranged.document_id),
                doc_type="contract",
                extracted_risks=v2_risks,
            ),
            tenant_id=tenant.id,
            review_row_id=arranged.review_row_id,
        )

    # A superseded V1 binding must fail closed; only the corrected V2 binding
    # can be approved. V1 remains immutable audit evidence.
    with pytest.raises(StaleCandidateError):
        await _commit_in(independent_sessions, tenant.id, v1)
    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [risk["title"] for risk in rows[0].payload["extracted_risks"]] == [
        risk["title"] for risk in v1_risks
    ]
    assert await _binding(db, arranged.review_row_id) == v2
    await _confirm_current_synthetic_review(
        independent_sessions, tenant.id, arranged.document_id
    )

    response = await _post_approve(
        request_sessions,
        tenant.id,
        arranged.review_item_id,
        saver=saver,
        app=arranged.app,
        sessions=independent_sessions,
    )
    assert response.current_status == ReviewStatus.APPROVED

    analysis = (
        await db.execute(
            select(Analysis)
            .where(Analysis.source_artifact_id == v2.artifact_id)
            .execution_options(populate_existing=True)
        )
    ).scalars().one()
    assert [risk["title"] for risk in analysis.result_json["risks"]] == [
        "V2 retained risk A",
        "V2 retained risk B",
    ]
    alerts = (
        await db.execute(
            select(Alert)
            .where(Alert.analysis_id == analysis.id)
            .order_by(Alert.title)
            .execution_options(populate_existing=True)
        )
    ).scalars().all()
    assert [alert.title for alert in alerts] == ["V2 retained risk A", "V2 retained risk B"]

    # A lost acknowledgement may requeue the V2 obligation. Its artifact-keyed
    # idempotency guard must only re-link this analysis, never duplicate alerts.
    async with independent_sessions(tenant.id) as session:
        await session.execute(
            text(
                "UPDATE system_recovery.trusted_projection_index "
                "SET materialization_state = 'pending' "
                "WHERE artifact_id = cast(:artifact_id as uuid)"
            ),
            {"artifact_id": str(v2.artifact_id)},
        )
    replay = await materialization_tasks.materialize_pending_artifact(
        artifact_id=v2.artifact_id,
        tenant_id=tenant.id,
        session_factory=independent_sessions,
    )
    assert replay == {
        "status": "already_materialized",
        "analysis_id": str(analysis.id),
        "qualifications": [],
        "reason": None,
    }
    replay_alerts = (
        await db.execute(
            select(Alert).where(Alert.analysis_id == analysis.id).execution_options(populate_existing=True)
        )
    ).scalars().all()
    assert len(replay_alerts) == 2
    assert graph_enqueues == [(arranged.project_id, tenant.id)]


# ── 6 / F: a stale/superseded approval fails closed ──────────────────────────


async def _review_rows(db: AsyncSession, document_id: UUID) -> list[ReviewItemORM]:
    return list(
        (
            await db.execute(
                select(ReviewItemORM)
                .where(ReviewItemORM.item_id == document_id)
                .order_by(ReviewItemORM.created_at)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def test_f_stale_decision_after_reanalysis_fails_closed_and_new_review_binds_v2(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id, title="Reviewed v1")
    reviewed = await _binding(db, arranged.review_row_id)

    # A gated re-analysis on the SAME (stable) thread lands while the human
    # is still looking at v1. It must not silently rebind that review: the
    # old review is closed and a NEW review is bound to exactly v2.
    await _propose(completion_sessions, arranged, tenant.id, title="Unreviewed v2")

    old = await _reload(db, ReviewItemORM, arranged.review_row_id)
    assert old.current_status == ReviewStatus.CLOSED
    assert CandidateBinding.from_json(old.review_metadata["candidate_binding"]) == reviewed
    assert old.review_metadata["closed_reason"] == "candidate_superseded"
    reviews = await _review_rows(db, arranged.document_id)
    assert len(reviews) == 2
    new = reviews[-1]
    assert new.current_status == ReviewStatus.PENDING_REVIEW_REQUIRED
    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.artifact_version, r.trust_state) for r in rows] == [
        (1, "superseded"),
        (2, "proposed"),
    ]
    assert CandidateBinding.from_json(new.review_metadata["candidate_binding"]) == (
        CandidateBinding(rows[1].artifact_id, arranged.document_id, 2, rows[1].artifact_hash)
    )
    assert new.review_metadata["supersedes_review_id"] == str(old.id)

    # Deciding the OLD review exactly (by its row id) fails closed, both ways.
    for decide in (_post_approve, _post_reject):
        with pytest.raises(HTTPException):
            await decide(
                request_sessions, tenant.id, arranged.review_row_id,
                saver=saver, app=arranged.app, sessions=independent_sessions,
            )
    assert await _canonical(independent_sessions, tenant.id, arranged.project_id) == []
    assert graph_enqueues == []
    analyses = (
        await db.execute(select(Analysis).where(Analysis.project_id == arranged.project_id))
    ).scalars().all()
    assert analyses == [], "a stale decision must not reach N17"

    # The new review commits exactly v2.
    await _post_approve(
        request_sessions, tenant.id, new.id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )
    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.artifact_version, r.trust_state) for r in rows] == [
        (1, "superseded"),
        (2, "trusted"),
    ]
    assert _titles(await _canonical(independent_sessions, tenant.id, arranged.project_id)) == [
        "Unreviewed v2"
    ]
    assert graph_enqueues == [(arranged.project_id, tenant.id)]


async def test_stale_screen_decision_pinned_to_replaced_row_never_reaches_successor(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    """The review UI addresses decisions by the shared item_id. With the V1
    modal still open, a re-analysis replaces V1's review by one bound to V2
    (same item_id). The stale click carries V1's row_id and must fail
    closed on that row -- never approve or reject the unseen V2."""
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id, title="Seen v1")
    await _propose(completion_sessions, arranged, tenant.id, title="Unseen v2")
    reviews = await _review_rows(db, arranged.document_id)
    old, new = reviews[0], reviews[-1]
    assert old.item_id == new.item_id == arranged.document_id

    for decide in (_post_approve, _post_reject):
        with pytest.raises(HTTPException) as refused:
            await decide(
                request_sessions, tenant.id, arranged.document_id,
                saver=saver, app=arranged.app, sessions=independent_sessions,
                row_id=old.id,
            )
        assert refused.value.status_code == 400
    successor = await _reload(db, ReviewItemORM, new.id)
    assert successor.current_status == ReviewStatus.PENDING_REVIEW_REQUIRED
    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.artifact_version, r.trust_state) for r in rows] == [
        (1, "superseded"),
        (2, "proposed"),
    ]
    assert graph_enqueues == []

    # A row that belongs to another item is never accepted.
    other_item = uuid4()
    with pytest.raises(HTTPException) as foreign:
        await _post_approve(
            request_sessions, tenant.id, other_item,
            saver=saver, app=arranged.app, sessions=independent_sessions,
            row_id=new.id,
        )
    assert foreign.value.status_code == 404

    # The current screen (V2's row) decides exactly V2.
    await _post_approve(
        request_sessions, tenant.id, arranged.document_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
        row_id=new.id,
    )
    assert _titles(await _canonical(independent_sessions, tenant.id, arranged.project_id)) == [
        "Unseen v2"
    ]


async def test_supersede_after_preflight_rolls_back_n17_with_the_trust_commit(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    monkeypatch,
    db: AsyncSession,
    test_user: User,
) -> None:
    """A re-analysis supersedes the approved candidate AFTER the last
    pre-flight but before N17. N17's analysis/alerts/WBS must never become
    canonical without the exact trusted transition: the candidate CAS runs
    inside N17's transaction, so N17 rolls back entirely."""
    from src.modules.hitl.application import resume_workflow_use_case as use_case_module
    from tests.modules.integration import test_p0b_crash_safe_resume_recovery as p0b

    # The resumed graph carries real risks and WBS, so a leaked N17 would
    # write alerts and replace the canonical WBS -- not just an analysis row.
    initial_state = p0b._initial_state
    monkeypatch.setattr(
        p0b,
        "_initial_state",
        lambda *args, **kwargs: {
            **initial_state(*args, **kwargs),
            "extracted_risks": _risks("Staged risk"),
            "extracted_wbs": [{"code": "1", "name": "Staged WBS"}],
        },
    )
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _seed_trusted(independent_sessions, arranged, tenant.id, "Prior trusted risk")
    await _propose(completion_sessions, arranged, tenant.id, title="Approved v1")

    real_verify = use_case_module.verify_trust_binding
    calls = {"n": 0}

    async def _verify_then_race(**kwargs: Any) -> Any:
        result = await real_verify(**kwargs)
        calls["n"] += 1
        if calls["n"] == 2:  # the post-acquire pre-flight, right before the graph
            await _propose(completion_sessions, arranged, tenant.id, title="Racing v2")
        return result

    monkeypatch.setattr(use_case_module, "verify_trust_binding", _verify_then_race)

    with pytest.raises(HTTPException):
        await _post_approve(
            request_sessions, tenant.id, arranged.review_item_id,
            saver=saver, app=arranged.app, sessions=independent_sessions,
        )

    assert calls["n"] == 2
    analyses = (
        await db.execute(
            select(Analysis)
            .where(Analysis.project_id == arranged.project_id)
            .execution_options(populate_existing=True)
        )
    ).scalars().all()
    assert analyses == [], "N17 outputs must roll back with the refused trust commit"
    # The dashboard/report headline reads the latest COMPLETED analysis
    # (asserted absent above); alerts and the canonical WBS are unchanged too.
    alerts = (
        await db.execute(select(Alert).where(Alert.project_id == arranged.project_id))
    ).scalars().all()
    assert alerts == []
    wbs = (
        await db.execute(select(WBSNodeORM).where(WBSNodeORM.project_id == arranged.project_id))
    ).scalars().all()
    assert wbs == []
    assert _titles(await _canonical(independent_sessions, tenant.id, arranged.project_id)) == [
        "Prior trusted risk"
    ]
    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.artifact_version, r.trust_state) for r in rows] == [
        (1, "trusted"),
        (2, "superseded"),
        (3, "proposed"),
    ]
    assert graph_enqueues == []


async def test_newer_trusted_completion_retires_bound_proposal(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    """V1 trusted -> V2 proposed+bound -> newer non-gated V3 trusted: V2 can
    never be approved over V3; V3 stays the sole canonical artifact."""
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _seed_trusted(independent_sessions, arranged, tenant.id, "V1")
    await _propose(completion_sessions, arranged, tenant.id, title="V2 proposal")
    stale = await _binding(db, arranged.review_row_id)
    completion_sessions["tenant"] = tenant.id
    await document_artifact_completion._persist_artifact(
        _final_state(arranged, tenant.id, gated=False, title="V3 newer")
    )

    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.artifact_version, r.trust_state, r.lifecycle_status) for r in rows] == [
        (1, "trusted", "superseded"),
        (2, "superseded", "superseded"),
        (3, "trusted", "active"),
    ]
    review = await _reload(db, ReviewItemORM, arranged.review_row_id)
    assert review.current_status == ReviewStatus.CLOSED

    with pytest.raises(HTTPException):
        await _post_approve(
            request_sessions, tenant.id, arranged.review_row_id,
            saver=saver, app=arranged.app, sessions=independent_sessions,
        )
    with pytest.raises(StaleCandidateError):
        await _commit_in(independent_sessions, tenant.id, stale)
    assert _titles(await _canonical(independent_sessions, tenant.id, arranged.project_id)) == [
        "V3 newer"
    ]
    assert graph_enqueues == [(arranged.project_id, tenant.id)], "only V3's completion"


async def test_reject_is_exact_binding_and_stale_reject_fails_closed(
    independent_sessions,  # noqa: F811
    db: AsyncSession,
    test_user: User,
    real_saver,  # noqa: F811
    completion_sessions,
    graph_enqueues,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id)
    bound = await _binding(db, arranged.review_row_id)

    forged = CandidateBinding(bound.artifact_id, bound.document_id, 1, "0" * 64)
    with pytest.raises(StaleCandidateError):
        await _reject_in(independent_sessions, tenant.id, forged)
    # Superseded (e.g. by a correction) -> rejecting the old version fails.
    async with independent_sessions(tenant.id) as s:
        await SqlAlchemyDocumentArtifactRepository(s).propose_correction(
            bound,
            DocumentArtifact(document_id=str(arranged.document_id), doc_type="contract"),
            tenant_id=tenant.id,
            review_row_id=arranged.review_row_id,
        )
    with pytest.raises(StaleCandidateError):
        await _reject_in(independent_sessions, tenant.id, bound)
    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.artifact_version, r.trust_state) for r in rows] == [
        (1, "superseded"),
        (2, "proposed"),
    ], "the stale rejection neither rejected nor touched the current proposal"


async def test_pending_count_and_projection_use_only_actionable_bound_proposals(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id)
    # An orphan PROPOSED row for another document, with no review at all.
    from uuid import uuid4

    from src.analysis.domain.trust import TrustState

    async with independent_sessions(tenant.id) as s:
        await SqlAlchemyDocumentArtifactRepository(s)._insert(
            DocumentArtifact(document_id=str(uuid4()), doc_type="contract"),
            project_id=arranged.project_id,
            tenant_id=tenant.id,
            trust_state=TrustState.PROPOSED,
            scoring=None,
        )
    async with independent_sessions(tenant.id) as s:
        pending = await SqlAlchemyDocumentArtifactRepository(s).list_pending_candidates(
            project_id=arranged.project_id, tenant_id=tenant.id
        )
    assert [p.binding.document_id for p in pending] == [arranged.document_id]
    assert pending[0].review_row_id == arranged.review_row_id


async def test_non_gated_completion_is_trusted_and_enqueues_once(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    completion_sessions["tenant"] = tenant.id

    await document_artifact_completion._persist_artifact(
        _final_state(arranged, tenant.id, gated=False, title="Auto-trusted risk")
    )

    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.trust_state, r.lifecycle_status) for r in rows] == [("trusted", "active")]
    assert graph_enqueues == [(arranged.project_id, tenant.id)]



# ── Coherence: trusted vs projected through the real dashboard endpoint ─────


async def _dashboard(maker, tenant_id: UUID, project_id: UUID) -> Any:
    """GET /coherence/dashboard/{project_id} on a fresh request session.

    A fresh session per call is also the reload/relogin case: nothing is
    cached between reads, so the state shown is the durable state.
    """
    from types import SimpleNamespace

    from sqlalchemy import text as sql_text

    from src.coherence.router import get_coherence_dashboard

    async with maker() as session:
        await session.execute(
            sql_text("SELECT set_config('app.current_tenant', :t, true)"),
            {"t": str(tenant_id)},
        )
        return await get_coherence_dashboard(
            project_id=project_id,
            current_user=SimpleNamespace(tenant_id=tenant_id),
            db=session,
            flags_service=None,
        )


async def test_dashboard_trusted_ignores_pending_and_projection_uses_it(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)

    empty = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    assert empty.trusted_score is None, "no trusted evidence -> null, never 0"
    assert (empty.projected_score, empty.pending_review_count) == (None, 0)
    assert empty.projection_status == "none"

    await _propose(completion_sessions, arranged, tenant.id)  # engine score 60, v1
    pending = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    assert pending.coherence_score is None
    assert pending.trusted_score is None
    async with independent_sessions(tenant.id) as s:
        candidates = await SqlAlchemyDocumentArtifactRepository(s).list_pending_candidates(
            project_id=arranged.project_id, tenant_id=tenant.id
        )
    expected = await _expected_projection(
        arranged.project_id, tenant.id, [candidates[0].artifact]
    )
    # The fixture has a literal but no revision-bound clause or physical
    # binding. It is not eligible for canonical risk scoring; a stored
    # candidate score must NOT resurrect an unverified projection.
    assert expected is None
    assert pending.projected_score is None
    assert pending.projection_baseline_score is None
    assert pending.projected_delta is None
    assert pending.pending_review_count == 1
    assert pending.projection_status == "unavailable"
    assert pending.projection_reason == "unassessed_unbound_risk_provenance"
    assert pending.projection_score_version is None

    # reload/relogin: a brand-new session sees the identical durable state.
    again = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    assert again.model_dump(exclude={"last_updated"}) == pending.model_dump(
        exclude={"last_updated"}
    )

    await _post_approve(
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )
    approved = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    # N8=90 belongs to the interrupted graph state, while the approved V2
    # candidate was independently persisted with different content. Its
    # provisional candidate score (60) cannot become the trusted score either:
    # publish no score until N8 runs against this exact trusted artifact.
    assert approved.trusted_score is approved.coherence_score is None
    assert approved.score_reason == "not_evaluated"
    assert approved.projected_score is None
    assert approved.pending_review_count == 0
    assert approved.projection_status == "none"


async def test_dashboard_publishes_resumed_n8_only_for_the_exact_approved_artifact(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    monkeypatch,
    db: AsyncSession,
    test_user: User,
) -> None:
    """Only a persisted A17 outcome for the exact approval becomes publishable.

    The resumed N8 state is not itself a dashboard outcome.  After APPROVE the
    dashboard must remain stale while it recovers/enqueues A17; only the
    durable ``CoherenceResult`` carrying both approval identities may publish
    the score.  A result for either another revision or another artifact is
    deliberately indistinguishable from no result.
    """
    from src.coherence.application import approved_evaluation as a17
    from tests.modules.integration import test_p0b_crash_safe_resume_recovery as p0b

    exact_risks = _risks("Exact V2 risk")
    initial_state = p0b._initial_state
    monkeypatch.setattr(
        p0b,
        "_initial_state",
        lambda *args, **kwargs: {
            **initial_state(*args, **kwargs),
            "extracted_risks": exact_risks,
        },
    )

    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    matching_state = _final_state(arranged, tenant.id, gated=True, title="Exact V2 risk")
    matching_state.update(
        {
            "extracted_risks": exact_risks,
            "coherence_score": 90,
            "coherence_score_version": "coherence-v1",
            "confidence_score": 0.0,
        }
    )
    await _propose(completion_sessions, arranged, tenant.id, state=matching_state)

    await _post_approve(
        request_sessions,
        tenant.id,
        arranged.review_item_id,
        saver=saver,
        app=arranged.app,
        sessions=independent_sessions,
    )
    stale = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    assert stale.evaluation_is_stale is True
    assert stale.trusted_score is stale.coherence_score is None
    assert stale.score_reason == "not_evaluated"

    async with independent_sessions(tenant.id) as session:
        approval = await a17.latest_approval(session, arranged.project_id, tenant.id)
        assert approval is not None
        wrong_revision = {
            **approval.metadata(),
            "a17_approved_revision_id": str(uuid4()),
        }
        wrong_artifact = {
            **approval.metadata(),
            "a17_approved_artifact_id": str(uuid4()),
        }
        session.add_all([
            CoherenceResultORM(
                project_id=arranged.project_id,
                tenant_id=tenant.id,
                global_score=90,
                category_scores={"TIME": 90},
                category_details=[],
                alerts=[],
                score_version="coherence-v1",
                scoring_snapshot=wrong_revision,
            ),
            CoherenceResultORM(
                project_id=arranged.project_id,
                tenant_id=tenant.id,
                global_score=90,
                category_scores={"TIME": 90},
                category_details=[],
                alerts=[],
                score_version="coherence-v1",
                scoring_snapshot=wrong_artifact,
            ),
        ])
        await session.commit()

    mismatched = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    assert mismatched.evaluation_is_stale is True
    assert mismatched.trusted_score is mismatched.coherence_score is None

    async with independent_sessions(tenant.id) as session:
        session.add(CoherenceResultORM(
            project_id=arranged.project_id,
            tenant_id=tenant.id,
            global_score=90,
            category_scores={"TIME": 90},
            category_details=[],
            alerts=[],
            score_version="coherence-v1",
            scoring_snapshot=approval.metadata(),
        ))
        await session.commit()

    approved = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    assert approved.evaluation_is_stale is False
    assert approved.trusted_score == approved.coherence_score == 90
    assert approved.score_reason is None
    assert graph_enqueues == [(arranged.project_id, tenant.id)]


async def test_dashboard_reject_removes_candidate_from_projection(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id)
    pending = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    assert pending.projected_score is None
    assert pending.projection_status == "unavailable"
    assert pending.pending_review_count == 1

    await _post_reject(
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )

    after = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    assert after.trusted_score is None, "reject leaves no trusted evidence"
    assert after.projected_score is None
    assert after.pending_review_count == 0


async def test_dashboard_correction_replaces_candidate_in_projection(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    from src.analysis.domain.trust import CandidateScoring

    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id)
    original = await _binding(db, arranged.review_row_id)

    corrected = DocumentArtifact.model_validate(
        {
            "document_id": str(arranged.document_id),
            "doc_type": "contract",
            "extracted_risks": _risks("Corrected", level="LOW"),
        }
    )
    before = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    async with independent_sessions(tenant.id) as s:
        await SqlAlchemyDocumentArtifactRepository(s).propose_correction(
            original,
            corrected,
            tenant_id=tenant.id,
            review_row_id=arranged.review_row_id,
            scoring=CandidateScoring(coherence_score=75.0, score_version="coherence-v1"),
        )

    view = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    assert view.pending_review_count == 1, "Vn+1 replaces Vn; it does not stack"
    assert view.projected_score == await _expected_projection(
        arranged.project_id, tenant.id, [corrected]
    )
    assert view.projected_score is None
    assert view.projection_status == "unavailable"
    assert before.projected_score is None
    assert view.projected_score != 75.0, "stored per-run scores are never used"
    # Verify actual correction replaced the pending candidate even though
    # neither ungrounded version may produce a numerical projection.
    async with independent_sessions(tenant.id) as session:
        candidates = await SqlAlchemyDocumentArtifactRepository(
            session
        ).list_pending_candidates(project_id=arranged.project_id, tenant_id=tenant.id)
    assert len(candidates) == 1
    assert candidates[0].artifact.extracted_risks[0].title == "Corrected"


# ── P0 race: a decision before the candidate is persisted/bound ─────────────


async def _operations(sessions, tenant_id: UUID, project_id: UUID) -> int:
    from sqlalchemy import text as sql_text

    async with sessions(tenant_id) as s:
        return int(
            (
                await s.execute(
                    sql_text(
                        "SELECT count(*) FROM resume_operations "
                        "WHERE project_id = cast(:p as uuid)"
                    ),
                    {"p": str(project_id)},
                )
            ).scalar_one()
        )


async def _decision_ready(db: AsyncSession, tenant_id: UUID, review_row_id: UUID) -> bool:
    from src.modules.hitl.adapters.http.router import _to_review_item_response
    from src.modules.hitl.adapters.persistence.repository import (
        SqlAlchemyReviewQueueRepository,
    )

    await _reload(db, ReviewItemORM, review_row_id)
    item = await SqlAlchemyReviewQueueRepository(session=db, tenant_id=tenant_id).get_review_item(
        review_row_id
    )
    assert item is not None
    return _to_review_item_response(item).decision_ready


async def test_decision_before_candidate_binding_fails_closed_then_succeeds_once(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    from tests.modules.integration.test_p0b_crash_safe_resume_recovery import N17_RUNS

    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    # The real N13 created and exposed the review; the completion hook has
    # NOT yet persisted/bound the candidate.
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    N17_RUNS.clear()
    review = await _reload(db, ReviewItemORM, arranged.review_row_id)
    assert review.review_metadata.get("trust_candidate_required") is True
    assert await _decision_ready(db, tenant.id, arranged.review_row_id) is False

    for decide in (_post_approve, _post_reject):
        with pytest.raises(HTTPException) as refused:
            await decide(
                request_sessions, tenant.id, arranged.review_item_id,
                saver=saver, app=arranged.app, sessions=independent_sessions,
            )
        assert refused.value.status_code == 400
        assert "not ready" in str(refused.value.detail)

    review = await _reload(db, ReviewItemORM, arranged.review_row_id)
    assert review.current_status == ReviewStatus.PENDING_REVIEW_REQUIRED, "no decision"
    assert await _operations(independent_sessions, tenant.id, arranged.project_id) == 0
    assert N17_RUNS == [], "no graph ran"
    assert graph_enqueues == []

    # The completion hook lands: persist + bind the exact candidate.
    await _propose(completion_sessions, arranged, tenant.id, title="Bound risk")
    assert await _decision_ready(db, tenant.id, arranged.review_row_id) is True

    await _post_approve(
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )
    await _post_approve(  # double click after the decision committed
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )

    review = await _reload(db, ReviewItemORM, arranged.review_row_id)
    assert review.current_status == ReviewStatus.APPROVED
    assert await _operations(independent_sessions, tenant.id, arranged.project_id) == 1
    assert len(N17_RUNS) == 1
    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [(r.trust_state, r.lifecycle_status) for r in rows] == [("trusted", "active")]
    assert graph_enqueues == [(arranged.project_id, tenant.id)]


async def test_reject_after_candidate_binding_succeeds(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    with pytest.raises(HTTPException):
        await _post_reject(
            request_sessions, tenant.id, arranged.review_item_id,
            saver=saver, app=arranged.app, sessions=independent_sessions,
        )
    await _propose(completion_sessions, arranged, tenant.id)

    response = await _post_reject(
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )

    assert response.current_status == ReviewStatus.REJECTED
    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert [r.trust_state for r in rows] == ["rejected"]
    assert graph_enqueues == []


async def test_legacy_review_without_marker_stays_decidable(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    """Pre-#714 reviews carry no marker and no candidate: unchanged behaviour."""
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    review = await _reload(db, ReviewItemORM, arranged.review_row_id)
    review.review_metadata = {
        k: v for k, v in review.review_metadata.items() if k != "trust_candidate_required"
    }
    await db.commit()
    assert await _decision_ready(db, tenant.id, arranged.review_row_id) is True

    response = await _post_approve(
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )

    assert response.current_status == ReviewStatus.APPROVED
    assert graph_enqueues == [], "nothing was proposed, so nothing becomes trusted"


async def test_escalated_review_is_decidable_through_the_fenced_path(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id)
    review = await _reload(db, ReviewItemORM, arranged.review_row_id)
    review.current_status = ReviewStatus.ESCALATED  # SLA job escalated it
    await db.commit()

    response = await _post_approve(
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )

    assert response.current_status == ReviewStatus.APPROVED
    assert await _operations(independent_sessions, tenant.id, arranged.project_id) == 1
    assert graph_enqueues == [(arranged.project_id, tenant.id)]


async def test_gated_candidate_without_any_review_gets_an_actionable_review(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    """HITL routing degraded at N13 (no review row): the proposal must not be
    orphaned -- a minimal pending review bound to it is opened."""
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await db.delete(await _reload(db, ReviewItemORM, arranged.review_row_id))
    await db.commit()

    await _propose(completion_sessions, arranged, tenant.id)

    reviews = await _review_rows(db, arranged.document_id)
    assert len(reviews) == 1
    review = reviews[0]
    assert review.current_status == ReviewStatus.PENDING_REVIEW_REQUIRED
    assert review.review_metadata["trust_candidate_required"] is True
    assert review.thread_id == f"document:{arranged.document_id}:analysis"
    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert CandidateBinding.from_json(review.review_metadata["candidate_binding"]) == (
        CandidateBinding(rows[0].artifact_id, arranged.document_id, 1, rows[0].artifact_hash)
    )
    assert graph_enqueues == []


# ── E: durable trusted -> ProjectGraph hand-off ──────────────────────────────


async def _obligations(sessions, tenant_id: UUID, project_id: UUID) -> list[Any]:
    from sqlalchemy import text as sql_text

    async with sessions(tenant_id) as s:
        return list(
            (
                await s.execute(
                    sql_text(
                        "SELECT artifact_id, artifact_version, projection_state, "
                        "enqueue_attempts FROM system_recovery.trusted_projection_index "
                        "WHERE project_id = cast(:p as uuid) ORDER BY artifact_version"
                    ),
                    {"p": str(project_id)},
                )
            ).all()
        )


async def _clear_obligations(sessions, tenant_id: UUID) -> None:
    from sqlalchemy import text as sql_text

    async with sessions(tenant_id) as s:
        await s.execute(sql_text("DELETE FROM system_recovery.trusted_projection_index"))


async def _run_graph(sessions, tenant_id: UUID, project_id: UUID, monkeypatch) -> dict:
    class _FakeGraph:
        async def ainvoke(self, _state):
            return {"node_results": []}

    monkeypatch.setattr(project_graph_tasks, "build_project_graph", lambda: _FakeGraph())
    async with sessions(tenant_id) as s:
        return await project_graph_tasks.run_project_graph_once(
            project_id=project_id,
            tenant_id=tenant_id,
            artifact_repository=SqlAlchemyDocumentArtifactRepository(s),
        )


async def test_trusted_commit_obligation_is_acknowledged_only_by_a_completed_graph_run(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
    monkeypatch,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    await _clear_obligations(independent_sessions, tenant.id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id)
    assert await _obligations(independent_sessions, tenant.id, arranged.project_id) == [], (
        "a PROPOSED candidate creates no projection obligation"
    )

    await _post_approve(
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )
    [obligation] = await _obligations(independent_sessions, tenant.id, arranged.project_id)
    assert obligation.projection_state == "pending", "written WITH the trusted commit"

    result = await _run_graph(independent_sessions, tenant.id, arranged.project_id, monkeypatch)
    assert result["projected_obligations"] == 1
    [obligation] = await _obligations(independent_sessions, tenant.id, arranged.project_id)
    assert obligation.projection_state == "projected"


async def test_lost_enqueue_is_repaired_by_the_reconciler_without_new_activity(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    request_sessions,  # noqa: F811
    completion_sessions,
    db: AsyncSession,
    test_user: User,
    monkeypatch,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    await _clear_obligations(independent_sessions, tenant.id)
    monkeypatch.setattr(project_snapshot_trigger, "enqueue_project_snapshot", lambda **_: None)

    async def broker_down(**_kwargs):
        raise ConnectionError("broker unavailable")

    monkeypatch.setattr(project_graph_tasks, "enqueue_project_graph", broker_down)
    monkeypatch.setattr(document_artifact_completion, "enqueue_project_graph", broker_down)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id)

    response = await _post_approve(
        request_sessions, tenant.id, arranged.review_item_id,
        saver=saver, app=arranged.app, sessions=independent_sessions,
    )
    assert response.current_status == ReviewStatus.APPROVED, "trusted commit never rolls back"
    assert _titles(await _canonical(independent_sessions, tenant.id, arranged.project_id))
    [obligation] = await _obligations(independent_sessions, tenant.id, arranged.project_id)
    assert obligation.projection_state == "pending", "the lost dispatch left durable evidence"

    # No further document activity. The beat reconciler repairs it.
    enqueued: list[tuple[UUID, UUID]] = []

    async def record(*, project_id, tenant_id, **_):
        enqueued.append((UUID(str(project_id)), UUID(str(tenant_id))))
        return True  # enqueue_project_graph reports whether a task was really queued

    async def enabled(_tenant_id):
        return True

    monkeypatch.setattr(project_graph_tasks, "enqueue_project_graph", record)
    monkeypatch.setattr(project_graph_tasks, "is_project_graph_enabled", enabled)
    counts = await project_graph_tasks.reconcile_trusted_projections(grace_seconds=0)
    assert enqueued == [(arranged.project_id, tenant.id)]
    assert counts["enqueued"] == 1
    [obligation] = await _obligations(independent_sessions, tenant.id, arranged.project_id)
    assert (obligation.projection_state, obligation.enqueue_attempts) == ("pending", 1)

    await _run_graph(independent_sessions, tenant.id, arranged.project_id, monkeypatch)
    enqueued.clear()
    counts = await project_graph_tasks.reconcile_trusted_projections(grace_seconds=0)
    assert enqueued == [], "a projected obligation is never re-dispatched"
    [obligation] = await _obligations(independent_sessions, tenant.id, arranged.project_id)
    assert obligation.projection_state == "projected"


async def test_reconciler_never_marks_flag_disabled_tenants_projected(
    independent_sessions,  # noqa: F811
    db: AsyncSession,
    test_user: User,
    real_saver,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    monkeypatch,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    await _clear_obligations(independent_sessions, tenant.id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    completion_sessions["tenant"] = tenant.id
    await document_artifact_completion._persist_artifact(
        _final_state(arranged, tenant.id, gated=False, title="Trusted")
    )

    async def disabled(_tenant_id):
        return False

    monkeypatch.setattr(project_graph_tasks, "is_project_graph_enabled", disabled)
    graph_enqueues.clear()
    counts = await project_graph_tasks.reconcile_trusted_projections(grace_seconds=0)
    assert counts["flag_disabled"] >= 1
    assert graph_enqueues == []
    [obligation] = await _obligations(independent_sessions, tenant.id, arranged.project_id)
    assert (obligation.projection_state, obligation.enqueue_attempts) == ("pending", 0)


async def test_older_projection_cannot_acknowledge_a_newer_trusted_version(
    independent_sessions,  # noqa: F811
    db: AsyncSession,
    test_user: User,
    real_saver,  # noqa: F811
    completion_sessions,
    graph_enqueues,
) -> None:
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    await _clear_obligations(independent_sessions, tenant.id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    completion_sessions["tenant"] = tenant.id
    await document_artifact_completion._persist_artifact(
        _final_state(arranged, tenant.id, gated=False, title="V1")
    )

    # An (older) ProjectGraph run loads V1 ...
    async with independent_sessions(tenant.id) as old_run:
        old_repo = SqlAlchemyDocumentArtifactRepository(old_run)
        await old_repo.list_trusted_for_project(
            project_id=arranged.project_id, tenant_id=tenant.id
        )
        # ... meanwhile V2 becomes trusted (its obligation obsoletes V1's).
        await document_artifact_completion._persist_artifact(
            _final_state(arranged, tenant.id, gated=False, title="V2")
        )
        acknowledged = await old_repo.mark_loaded_projected(
            project_id=arranged.project_id, tenant_id=tenant.id
        )

    assert acknowledged == 0
    rows = await _obligations(independent_sessions, tenant.id, arranged.project_id)
    assert [(r.artifact_version, r.projection_state) for r in rows] == [
        (1, "obsolete"),
        (2, "pending"),
    ], "V2 stays pending until a run that actually loaded V2 completes"


async def test_g1_uncited_technical_wbs_candidate_cannot_cross_trusted_boundary(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    """Real PG: a 6-WBS/0-citation technical candidate remains PROPOSED.

    This protects the case where the tenant is in transitional HITL mode OFF;
    authority/grants do not substitute for source evidence at commit time.
    """
    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    state = _final_state(arranged, tenant.id, gated=True, title="FAT risk")
    state["doc_type"] = "technical_spec"
    state["extracted_wbs"] = [
        {"code": f"1.{i}", "name": f"Proposed technical task {i}", "description": "Not source verified"}
        for i in range(1, 7)
    ]
    state["citations"] = []
    await _propose(completion_sessions, arranged, tenant.id, state=state)

    rows = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert len(rows) == 1
    proposed = rows[0]
    assert proposed.trust_state == "proposed"
    binding = CandidateBinding(
        artifact_id=proposed.artifact_id,
        document_id=proposed.document_id,
        artifact_version=proposed.artifact_version,
        artifact_hash=proposed.artifact_hash,
    )

    async with independent_sessions(tenant.id) as session:
        with pytest.raises(StaleCandidateError, match="TECHNICAL_WBS_SOURCE_EVIDENCE"):
            await SqlAlchemyDocumentArtifactRepository(session).verify_candidate(
                binding, tenant_id=tenant.id
            )

    with pytest.raises(StaleCandidateError, match="TECHNICAL_WBS_SOURCE_EVIDENCE"):
        await _commit_in(independent_sessions, tenant.id, binding)

    after = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert len(after) == 1 and after[0].trust_state == "proposed"
    assert await _canonical(independent_sessions, tenant.id, arranged.project_id) == []
    assert graph_enqueues == []


async def test_g1_pre_hitl_technical_spec_is_proposed_with_literal_citations(
    real_saver,  # noqa: F811
    independent_sessions,  # noqa: F811
    completion_sessions,
    graph_enqueues,
    db: AsyncSession,
    test_user: User,
) -> None:
    """Real PG: a source-cited technical candidate can be reviewed, not auto-trusted.

    N15 runs only after a human resume. The source-citation seam before
    N13 must already persist exact WBS citations into the initial artifact.
    """
    from src.analysis.adapters.graph.nodes import _stamp_pre_hitl_technical_wbs_evidence

    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    quote = "Factory acceptance testing shall be completed no later than 2027-06-10"
    state = _final_state(arranged, tenant.id, gated=True, title="FAT evidence")
    state["doc_type"] = "technical_spec"
    state["document_text"] = "6.3 Factory Acceptance Test: " + quote + " before dispatch."
    state["anonymized_text"] = state["document_text"]
    state["extracted_wbs"] = [{
        "code": "1.2",
        "name": "Factory Acceptance Test",
        "description": "Complete FAT before dispatch",
        "source_quote": quote,
    }]
    _stamp_pre_hitl_technical_wbs_evidence(state)
    assert state["citation_validation_passed"] is True
    await _propose(completion_sessions, arranged, tenant.id, state=state)

    [proposed] = await _rows(independent_sessions, tenant.id, arranged.document_id)
    assert proposed.trust_state == "proposed"
    assert proposed.payload["citations"] == [{
        "type": "wbs",
        "item": "1.2",
        "quote": quote,
        "found_in_source": True,
    }]
    binding = CandidateBinding(
        artifact_id=proposed.artifact_id,
        document_id=proposed.document_id,
        artifact_version=proposed.artifact_version,
        artifact_hash=proposed.artifact_hash,
    )
    async with independent_sessions(tenant.id) as session:
        await SqlAlchemyDocumentArtifactRepository(session).verify_candidate(
            binding, tenant_id=tenant.id
        )

    assert await _canonical(independent_sessions, tenant.id, arranged.project_id) == []
    assert graph_enqueues == []


async def test_a17_recovers_lost_publication_and_serializes_duplicate_tasks(
    real_saver, independent_sessions, request_sessions, completion_sessions, graph_enqueues,
    monkeypatch, db: AsyncSession, test_user: User,
) -> None:
    from unittest.mock import AsyncMock, Mock

    from src.coherence.adapters.persistence.models import CoherenceResultORM
    from src.coherence.application import approved_evaluation as a17

    saver, register = real_saver
    tenant = await db.get(Tenant, test_user.tenant_id)
    arranged = await _arrange(db, tenant, saver, register, with_candidate=False)
    await _propose(completion_sessions, arranged, tenant.id)
    lost = AsyncMock()  # successful final commit, no Celery publication
    monkeypatch.setattr(a17, "enqueue_after_approval", lost)
    for _ in range(2):
        await _post_approve(request_sessions, tenant.id, arranged.review_item_id,
                            saver=saver, app=arranged.app, sessions=independent_sessions)
    lost.assert_awaited_once()

    publish = Mock()
    monkeypatch.setattr(a17, "enqueue", publish)
    pending = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    assert pending.evaluation_is_stale and pending.trusted_score is None
    publish.assert_called_once()
    approval = publish.call_args.args[2]
    assert approval.artifact_id == lost.await_args.args[2]

    async def persist(session, project, tenant_id, approved):
        session.add(CoherenceResultORM(
            project_id=project, tenant_id=tenant_id, global_score=73,
            category_scores={"TIME": 73}, category_details=[], alerts=[],
            score_version="coherence-v1", scoring_snapshot=approved.metadata(),
        ))
        await asyncio.sleep(0.05)  # second worker must wait for the real PG lock

    evaluation = AsyncMock(side_effect=persist)
    monkeypatch.setattr(a17, "evaluate", evaluation)

    async def deliver():
        async with independent_sessions(tenant.id) as session:
            return await a17.run_evaluation(session, arranged.project_id, tenant.id, approval)

    actual_latest = a17.latest_approval
    monkeypatch.setattr(a17, "latest_approval", AsyncMock(side_effect=[approval, a17.ApprovedRevision(uuid4(), uuid4())]))
    assert await deliver() == "superseded"
    monkeypatch.setattr(a17, "latest_approval", actual_latest)
    async with independent_sessions(tenant.id) as session:
        assert await a17.load_outcome(session, arranged.project_id, tenant.id, approval) == (None, None)
    evaluation.reset_mock()
    assert sorted(await asyncio.gather(deliver(), deliver())) == ["already_evaluated", "completed"]
    evaluation.assert_awaited_once()
    publish.reset_mock()
    fresh = await _dashboard(request_sessions, tenant.id, arranged.project_id)
    assert not fresh.evaluation_is_stale and fresh.trusted_score == 73
    publish.assert_not_called()
