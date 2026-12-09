"""ADR-034 offline persistence and concurrency tests with simulated SQL rows.

The application and repository projection logic are real; the test does not
connect to PostgreSQL, Celery, providers, or pilot data.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.analysis.adapters.persistence.document_artifact_repository import (
    SqlAlchemyDocumentArtifactRepository,
)
from src.analysis.adapters.persistence.models import Alert, Analysis, DocumentArtifactORM
from src.analysis.application import risk_alert_reconciliation as reconciliation
from src.analysis.application import selective_review as service
from src.analysis.application import selective_review_adapters as adapters
from src.analysis.domain.selective_review import (
    KEY,
    alert_id,
    candidate_binding,
    candidate_items,
    confirmed_projection,
    coverage_fields,
    global_coverage_status,
    requires_review,
    risk_hash,
)
from src.analysis.domain.trust import StaleCandidateError, TrustState, artifact_digest
from src.core.approval import ApprovalStatus
from src.modules.hitl.adapters.persistence.models import ReviewItemORM
from src.modules.hitl.domain.entities import ReviewStatus
from src.temporal.adapters.persistence.models import ProjectEventORM

pytestmark = pytest.mark.unit


def _risk(n, *, gate=True):
    status = "NOT_VERIFIED" if gate and n == 5 else "VERIFIED_EXACT"
    return {
        "title": f"Synthetic finding {n}", "description": "Synthetic interpretation",
        "category": "LEGAL", "severity": None,
        "severity_proposed": "CRITICAL" if gate and n < 3 else "HIGH",
        "severity_status": "PROPOSED_UNVALIDATED",
        "finding_type": "INCOHERENCIA" if gate and n in (3, 4) else "RIESGO",
        "epc_control_id": "EPC-02", "negotiation_ask": "Synthetic ask",
        "cross_check_status": "NOT_VERIFIED" if status == "NOT_VERIFIED" else "VERIFIED",
        "verification_citations": [{
            "text": "Synthetic contractual clause", "status": status,
            "actual_page": None if status == "NOT_VERIFIED" else 1,
            "original_spans": [] if status == "NOT_VERIFIED" else [{"page": 1, "start": 10, "end": 38}],
            "analysis_span": None if status == "NOT_VERIFIED" else [10, 38],
        }],
    }


class Store:
    def __init__(self):
        self.artifacts = []
        self.alerts = {}
        self.analyses = []
        self.reviews = []
        self.events = []
        self.obligations = []
        self.lock = asyncio.Lock()

    @property
    def candidate(self):
        return next(a for a in self.artifacts if a.trust_state == "proposed")

    @property
    def active(self):
        return next((a for a in self.artifacts if a.trust_state == "trusted" and a.lifecycle_status == "active"), None)

    async def scalar(self, query):
        entity = query.column_descriptions[0]["entity"]
        params = query.compile().params.values()
        if entity is DocumentArtifactORM:
            if "trusted" in params:
                return self.active
            return next((a for a in self.artifacts if a.trust_state == "proposed"), None)
        if entity is Analysis:
            return self.analyses[0] if self.analyses else None
        raise AssertionError(f"Unexpected scalar entity {entity}")

    async def execute(self, query):
        assert query.is_update
        active = self.active
        if active is not None and active.artifact_id in query.compile().params.values():
            active.lifecycle_status = "superseded"
            return SimpleNamespace(scalar_one_or_none=lambda: active.artifact_id)
        return SimpleNamespace(scalar_one_or_none=lambda: None)

    def add(self, row):
        if isinstance(row, Alert):
            assert row.id not in self.alerts
            self.alerts[row.id] = row
        elif isinstance(row, Analysis):
            self.analyses.append(row)
        elif isinstance(row, ReviewItemORM):
            self.reviews.append(row)
        elif isinstance(row, ProjectEventORM):
            self.events.append(row)
        else:
            raise AssertionError(type(row))

    async def flush(self):
        pass


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setenv("C2PRO_SELECTIVE_REVIEW", "1")
    monkeypatch.setenv("C2PRO_N4_ENGINE", "review_global_v1")
    store = Store()
    tenant, project, document, revision, run = [uuid4() for _ in range(5)]
    authority = SimpleNamespace(tenant_id=tenant, document_id=document, revision_id=revision, generation=1, fencing_token=2)
    monkeypatch.setattr(service, "current_authority", lambda: authority)
    monkeypatch.setattr(service, "fence_current", AsyncMock())
    monkeypatch.setattr(service, "lock_document", AsyncMock(return_value=True))
    monkeypatch.setattr(service, "lock_project", AsyncMock(return_value=True))
    monkeypatch.setattr(service, "_require_current_revision", AsyncMock())
    monkeypatch.setattr(adapters, "authorize_decision", AsyncMock())

    @asynccontextmanager
    async def sessions(tenant_id):
        assert tenant_id == tenant
        async with store.lock:
            yield store

    monkeypatch.setattr(service, "get_session_with_tenant", sessions)

    async def insert(self, artifact, *, project_id, tenant_id, trust_state, scoring):
        payload = artifact.model_dump(mode="json")
        for key in ("structured_source", "decision_snapshot"):
            if payload.get(key) is None:
                payload.pop(key, None)
        row = DocumentArtifactORM(
            artifact_id=uuid4(), tenant_id=tenant_id, project_id=project_id,
            document_id=document, document_revision_id=revision, payload=payload,
            artifact_hash=artifact_digest(payload), artifact_version=len(store.artifacts) + 1,
            trust_state=trust_state.value, lifecycle_status="active", scoring=None,
        )
        store.artifacts.append(row)
        return row

    async def obligation(self, row):
        store.obligations.append(row.artifact_id)

    async def get_alert(session, tenant_id, project_id, revision_id, finding_hash):
        assert (tenant_id, project_id, revision_id) == (tenant, project, revision)
        return store.alerts.get(alert_id(tenant, revision, finding_hash))

    async def get_review(session, candidate):
        return store.reviews[0] if store.reviews else None

    async def get_candidate(session, tenant_id, project_id, binding):
        assert (tenant_id, project_id, binding) == (tenant, project, candidate_binding(store.candidate))
        return store.candidate

    monkeypatch.setattr(SqlAlchemyDocumentArtifactRepository, "_insert", insert)
    monkeypatch.setattr(SqlAlchemyDocumentArtifactRepository, "_record_projection_obligation", obligation)
    monkeypatch.setattr(SqlAlchemyDocumentArtifactRepository, "_supersede_proposed", AsyncMock(return_value=[]))
    monkeypatch.setattr(SqlAlchemyDocumentArtifactRepository, "_close_superseded_reviews", AsyncMock())
    monkeypatch.setattr(service, "_load_alert", get_alert)
    monkeypatch.setattr(service, "_review_for_candidate", get_review)
    monkeypatch.setattr(service, "_load_candidate", get_candidate)
    monkeypatch.setattr(service, "_bind_risk_alert_sources", AsyncMock(side_effect=lambda **kw: kw["risks"]))
    reconcile = AsyncMock(return_value=[])
    monkeypatch.setattr(reconciliation, "reconcile_risk_alerts", reconcile)
    state = {
        "tenant_id": str(tenant), "project_id": str(project), "document_id": str(document),
        "document_revision_id": str(revision), "doc_type": "contract", "n4_incremental_run_id": str(run),
        "n4_review_diagnostics": {"schema": "n4_review_diagnostics/v1", "engine": "review_global_v1",
            "run_id": str(run), "diagnostics": {"control_coverage": [[f"EPC-{n:02}", "CON_RIESGO"] for n in range(1,21)]}},
        "extracted_risks": [_risk(n) for n in range(38)],
    }
    return SimpleNamespace(store=store, state=state, tenant=tenant, project=project, revision=revision, reconcile=reconcile)


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", [True, False])
async def test_38_provisional_alerts_selective_gate_and_idempotent_replay(offline, gate):
    o = offline
    if not gate:
        o.state["extracted_risks"] = [_risk(n, gate=False) for n in range(38)]
    first = await service.persist_provisional_run(o.state)
    second = await service.persist_provisional_run(o.state)
    assert first == second
    assert len(o.store.artifacts) == 1 and len(o.store.analyses) == 1
    assert o.store.candidate.trust_state == TrustState.PROPOSED.value
    assert len(o.store.alerts) == 38
    for alert in o.store.alerts.values():
        assert alert.alert_metadata["control_coverage"] == [
            {"epc_control_id": f"EPC-{n:02}", "status": "CON_RIESGO"} for n in range(1, 21)
        ]
    for ordinal, risk in enumerate(o.store.candidate.payload["extracted_risks"]):
        digest = risk_hash(risk)
        row = o.store.alerts[alert_id(o.tenant, o.revision, digest)]
        assert row.alert_metadata["finding_hash"] == digest
        assert row.alert_metadata["hitl_review_row_id"] == (
            str(o.store.reviews[0].id) if gate and ordinal < 6 else None
        )
    assert all(a.approval_status == ApprovalStatus.PENDING and a.status.value == "open" for a in o.store.alerts.values())
    assert len(o.store.reviews) == int(gate)
    assert first["human_approval_required"] is gate
    if gate:
        review = o.store.reviews[0]
        assert review.review_metadata[KEY]["ordinals"] == list(range(6))
        assert review.item_data["gate_count"] == 6
        assert review.item_data["review_mode"] == "SELECTIVE_PER_FINDING"
        assert len(review.item_data["control_coverage"]) == 20
    assert o.store.active is None and not o.store.obligations
    assert o.store.analyses[0].coherence_score is None
    assert all(a.alert_metadata["quotes"][0]["page"] is not None or
               a.alert_metadata["quotes"][0]["status"] == "NOT_VERIFIED" for a in o.store.alerts.values())
    assert len(o.store.events) == 0
    o.reconcile.assert_not_awaited()


async def _decide(o, n, actor, action="CONFIRMED", reason=None, review=False):
    candidate = o.store.candidate
    risk = candidate.payload["extracted_risks"][n]
    async with o.store.lock:
        return await service.decide_finding(
            o.store, tenant=o.tenant, project=o.project, binding=candidate_binding(candidate),
            ordinal=n, finding_hash=risk_hash(risk), actor=actor, action=action, reason=reason,
            review_row_id=o.store.reviews[0].id if review else None,
            expected_ledger_revision=0 if review else None,
            idempotency_key=f"synthetic-decision-{n}" if review else None,
        )


@pytest.mark.asyncio
async def test_two_simultaneous_confirmations_preserve_both_and_dismissal_never_trusts(offline):
    o = offline
    await service.persist_provisional_run(o.state)
    actor1, actor2 = uuid4(), uuid4()
    await asyncio.gather(_decide(o, 0, actor1, review=True), _decide(o, 1, actor2, review=True))
    active = o.store.active
    trusted = [a for a in o.store.artifacts if a.trust_state == "trusted"]
    assert len(trusted) == 2 and trusted[0].lifecycle_status == "superseded"
    assert active is trusted[1]
    assert len(trusted[0].payload["extracted_risks"]) == 1
    assert {r["title"] for r in active.payload["extracted_risks"]} == {"Synthetic finding 0", "Synthetic finding 1"}
    assert all(r["severity"] == "CRITICAL" for r in active.payload["extracted_risks"])
    assert active.payload[KEY]["previous_binding"] == candidate_binding(trusted[0]).as_json()
    assert {d["actor"] for d in active.payload[KEY]["confirmations"]} == {str(actor1), str(actor2)}
    assert len(o.store.candidate.payload["extracted_risks"]) == 38
    assert artifact_digest(o.store.candidate.payload) == o.store.candidate.artifact_hash
    assert len(o.store.obligations) == 2
    assert o.reconcile.await_count == 2
    assert len(o.reconcile.await_args.args[2]) == 2
    assert o.reconcile.await_args.args[1].trusted_projection_only is True
    with pytest.raises(StaleCandidateError, match="DECISION_INVALID"):
        await _decide(o, 2, actor1, action="DISMISSED", reason="")
    await _decide(o, 2, actor1, action="DISMISSED", reason="Synthetic no procede")
    assert o.store.active is active and len(o.store.obligations) == 2
    assert len(o.store.events) == 3
    assert o.store.events[-1].payload["projection"] is None
    _, replayed = await _decide(o, 0, actor1, review=True)
    assert replayed and len(o.store.events) == 3
    with pytest.raises(StaleCandidateError, match="ALREADY_DECIDED"):
        await _decide(o, 2, actor1)
    assert o.store.reviews[0].current_status == ReviewStatus.PENDING_REVIEW_REQUIRED


def test_overlap_is_one_gate_not_three():
    risk = _risk(5)
    risk["severity_proposed"] = "CRITICAL"
    risk["finding_type"] = "INCOHERENCIA"
    assert requires_review(risk)
    assert not requires_review(_risk(20))


@pytest.mark.asyncio
async def test_projection_cas_retry_reloads_competing_confirmation(offline, monkeypatch):
    o = offline
    await service.persist_provisional_run(o.state)
    await _decide(o, 0, uuid4())
    candidate = o.store.candidate
    binding = candidate_binding(candidate)
    first = o.store.active
    actor = uuid4()

    def entry(n):
        return {"action": "CONFIRMED", "actor": str(actor), "at": "2026-12-08T00:00:00Z",
                "event_id": str(uuid4()), "candidate_hash": binding.artifact_hash,
                "finding_hash": risk_hash(candidate.payload["extracted_risks"][n])}

    winning = entry(1)
    losing = entry(2)
    original_execute = o.store.execute
    calls = 0

    async def collide_once(query):
        nonlocal calls
        calls += 1
        if calls == 1:
            # Inject the exact SQL-CAS failure: another commit wins between
            # SELECT and UPDATE, so the first update returns no row.
            artifact = confirmed_projection(
                candidate=candidate.payload, binding=binding, previous=first.payload,
                confirmation=winning, previous_binding=candidate_binding(first).as_json(),
            )
            first.lifecycle_status = "superseded"
            await SqlAlchemyDocumentArtifactRepository(o.store)._insert(
                artifact, project_id=o.project, tenant_id=o.tenant,
                trust_state=TrustState.TRUSTED, scoring=None,
            )
            return SimpleNamespace(scalar_one_or_none=lambda: None)
        return await original_execute(query)

    monkeypatch.setattr(o.store, "execute", collide_once)
    result = await SqlAlchemyDocumentArtifactRepository(o.store).advance_selective_projection(candidate, losing)
    assert calls == 2
    assert {r["title"] for r in result.payload["extracted_risks"]} == {
        "Synthetic finding 0", "Synthetic finding 1", "Synthetic finding 2",
    }
    assert len(result.payload[KEY]["confirmations"]) == 3
    assert result.payload[KEY]["previous_binding"] == candidate_binding(o.store.artifacts[-2]).as_json()
    assert [a.lifecycle_status for a in o.store.artifacts if a.trust_state == "trusted"] == [
        "superseded", "superseded", "active",
    ]


def _coverage_by_control(rows):
    assert [row["epc_control_id"] for row in rows] == [f"EPC-{n:02}" for n in range(1, 21)]
    return {row["epc_control_id"]: row["status"] for row in rows}


@pytest.mark.parametrize("diagnostic", [
    None, {}, {"engine": "legacy"}, {"engine": "review_global_v1", "diagnostics": {}},
    {"engine": "review_global_v1", "diagnostics": {"control_coverage": None}},
    {"engine": "review_global_v1", "diagnostics": {"control_coverage": []}},
])
def test_required_coverage_without_data_is_not_evaluated(diagnostic):
    assert set(_coverage_by_control(coverage_fields(diagnostic)).values()) == {"NO_EVALUADO"}


def test_coverage_maps_all_model_states_without_using_findings():
    raw = [["EPC-01", "CONFORME"], ["EPC-02", "CON_RIESGO"], ["EPC-03", "AUSENTE"],
           ["EPC-04", "EN_DOCUMENTO_NO_APORTADO"], ["EPC-05", "NO_APLICA"]]
    result = _coverage_by_control(coverage_fields({
        "engine": "review_global_v1", "diagnostics": {"control_coverage": raw},
    }))
    assert list(result.values()) == [
        "CUBIERTO", "CON_RIESGO", "AUSENTE", "NO_EVALUADO", "NO_EVALUADO",
        *(["NO_EVALUADO"] * 15),
    ]
    assert raw[0] == ["EPC-01", "CONFORME"]


def test_partial_unknown_duplicate_and_malformed_coverage_never_becomes_covered():
    result = _coverage_by_control(coverage_fields({"engine": "review_global_v1", "diagnostics": {
        "control_coverage": [
            ["EPC-01", "CONFORME"], ["EPC-02", "CON_RIESGO"], ["EPC-02", "CONFORME"],
            ["EPC-03", "CONFORME"], ["EPC-03", "CONFORME"],
            ["EPC-04", "UNKNOWN"], ["EPC-05"], ["EPC-06", []], ["EPC-07", "AUSENTE"],
            [["EPC-08"], "CONFORME"], ["EPC-99", "CONFORME"],
        ],
    }}))
    assert result["EPC-01"] == "CUBIERTO"
    assert result["EPC-07"] == "AUSENTE"
    assert all(value == "NO_EVALUADO" for key, value in result.items() if key not in {"EPC-01", "EPC-07"})


@pytest.mark.asyncio
async def test_zero_findings_zero_gate_still_publishes_required_coverage(offline):
    o = offline
    o.state["extracted_risks"] = []
    o.state["n4_review_diagnostics"]["diagnostics"]["control_coverage"] = [
        ["EPC-01", "CONFORME"], ["EPC-02", "EN_DOCUMENTO_NO_APORTADO"],
    ]
    result = await service.persist_provisional_run(o.state)
    assert not result["human_approval_required"]
    assert not o.store.alerts and not o.store.reviews and o.store.active is None
    session = SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [o.store.candidate])))
    [summary] = await adapters.list_selective_review_summaries(session, tenant=o.tenant, project=o.project)
    assert summary.finding_count == 0
    assert summary.coverage_status == "LEGACY"
    wire = summary.model_dump(mode="json")
    states = _coverage_by_control(wire["control_coverage"])
    assert states["EPC-01"] == "CUBIERTO"
    assert all(state == "NO_EVALUADO" for key, state in states.items() if key != "EPC-01")


def test_alert_wire_coverage_is_required_even_if_stored_copy_is_missing():
    from src.alerts.application.mappers.alert_mapper import AlertMapper
    from src.alerts.domain.enums import AlertSeverity, AlertStatus
    from src.alerts.domain.enums import ApprovalStatus as DomainApprovalStatus
    from src.alerts.domain.models import Alert as DomainAlert

    alert = DomainAlert(
        id=uuid4(), project_id=uuid4(), severity=AlertSeverity.HIGH, category="legal",
        status=AlertStatus.OPEN, approval_status=DomainApprovalStatus.PENDING,
        rule_id=None, title="Synthetic", description="Synthetic",
        alert_metadata={KEY: {"schema": "adr034/v1", "kind": "candidate"}},
    )
    response = AlertMapper.to_response(alert, uuid4()).model_dump(mode="json")
    assert set(_coverage_by_control(response["alert_metadata"]["control_coverage"]).values()) == {"NO_EVALUADO"}
    alert.alert_metadata["control_coverage"] = [
        {"epc_control_id": "EPC-01", "status": "CUBIERTO"},
        {"epc_control_id": "EPC-02", "status": "AUSENTE"},
        {"epc_control_id": "EPC-03", "status": "INVALID"},
    ]
    response = AlertMapper.to_response(alert, uuid4()).model_dump(mode="json")
    states = _coverage_by_control(response["alert_metadata"]["control_coverage"])
    assert states["EPC-01"] == "CUBIERTO"
    assert states["EPC-02"] == "AUSENTE"
    assert states["EPC-03"] == "NO_EVALUADO"
    assert states["EPC-20"] == "NO_EVALUADO"

@pytest.mark.asyncio
async def test_partial_coverage_requires_acknowledgement_without_creating_trust(offline):
    o = offline
    diagnostic = o.state["n4_review_diagnostics"]
    diagnostic["complete"] = False
    diagnostic["diagnostics"].update({
        "page_count": 74,
        "section_coverage": [
            {"page_start": 1, "page_end": 39, "status": "EXAMINED"},
            {"page_start": 40, "page_end": 40, "status": "NOT_EXAMINED"},
            {"page_start": 41, "page_end": 74, "status": "EXAMINED"},
        ],
        "control_coverage": [[f"EPC-{n:02}", "NOT_EXAMINED"] for n in range(1, 21)],
    })
    o.state["extracted_risks"] = []
    result = await service.persist_provisional_run(o.state)
    assert result["selective_review_completed"] and result["human_approval_required"]
    assert o.store.candidate.payload["extracted_risks"] == []
    assert len(o.store.alerts) == len(o.store.reviews) == 1
    review = o.store.reviews[0]
    assert review.review_metadata[KEY]["ordinals"] == [0]
    assert review.item_data["gate_count"] == 1
    notice, = candidate_items(o.store.candidate.payload)
    assert notice["coverage_notice"]["sections"] == [
        {"page_start": 40, "page_end": 40, "status": "NOT_EXAMINED"},
    ]
    digest = risk_hash(notice)
    actor = uuid4()
    args = {"tenant": o.tenant, "project": o.project, "binding": candidate_binding(o.store.candidate),
                "ordinal": 0, "finding_hash": digest, "actor": actor, "reason": None}
    with pytest.raises(StaleCandidateError):
        await service.decide_finding(o.store, **{**args, "reason": "synthetic"}, action="DISMISSED")
    alert, replay = await service.decide_finding(o.store, **args, action="CONFIRMED")
    assert not replay and alert.approval_status == ApprovalStatus.APPROVED
    assert review.current_status == ReviewStatus.CLOSED
    assert o.store.active is None and not o.store.obligations
    assert o.store.events[-1].event_type == "selective_review.coverage_decided"
    assert o.store.events[-1].payload["projection"] is None
    assert candidate_items(o.store.candidate.payload) == [notice]
    assert not (await service.persist_provisional_run(o.state))["human_approval_required"]
    assert len(o.store.alerts) == 1
    o.reconcile.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("complete, inventory, controls, expected", [
    (False, [
        {"page_start": 1, "page_end": 39, "status": "EXAMINED"},
        {"page_start": 41, "page_end": 74, "status": "NOT_EXAMINED"},
    ], [], "COMPLETE_WITH_GAPS"),
    (False, None, [["INVALID", "NOT_EXAMINED"]], "COMPLETE_WITH_GAPS"),
    (True, [{"page_start": 1, "page_end": 39, "status": "EXAMINED"}], [], "UNKNOWN"),
    (True, [{"page_start": 1, "page_end": 74, "status": "EXAMINED"}], [], "COMPLETE"),
])
async def test_global_coverage_wire_and_gate_fail_closed(offline, complete, inventory, controls, expected):
    o = offline
    diagnostic = o.state["n4_review_diagnostics"]
    diagnostic["complete"] = complete
    diagnostic["diagnostics"].update({
        "page_count": 74,
        "control_coverage": controls,
    })
    if inventory is not None:
        diagnostic["diagnostics"]["section_coverage"] = inventory
    assert global_coverage_status(diagnostic) == expected
    o.state["extracted_risks"] = []
    result = await service.persist_provisional_run(o.state)
    blocked = expected != "COMPLETE"
    assert result["human_approval_required"] is blocked
    assert o.store.candidate.payload["extracted_risks"] == []
    assert len(o.store.reviews) == int(blocked)
    notices = candidate_items(o.store.candidate.payload)
    assert len(notices) == int(blocked)
    if blocked:
        assert requires_review(notices[0])
        assert notices[0]["coverage_notice"]["sections"] == []
        assert "Inventario de páginas no acreditado" in notices[0]["description"]
    assert o.store.active is None and not o.store.obligations
    session = SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [o.store.candidate])))
    [summary] = await adapters.list_selective_review_summaries(session, tenant=o.tenant, project=o.project)
    assert summary.finding_count == 0 and summary.coverage_status == expected
    assert summary.page_count == 74
    assert summary.section_coverage == (None if blocked else inventory)
