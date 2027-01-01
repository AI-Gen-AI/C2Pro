"""PQ-HITL-04B2: trusted-context writer is ledger-only, never a final approval."""

from uuid import uuid4

import pytest

from src.analysis.domain.trust import artifact_digest
from src.modules.hitl.adapters.persistence.finding_decision_writer import (
    FindingDecisionIdempotencyConflict,
    FindingDecisionIdentityError,
    FindingDecisionLedgerWriter,
    FindingDecisionRevisionConflict,
)
from src.modules.hitl.domain.finding_decision import (
    CandidateReviewIdentity,
    FindingDecisionAction,
    FindingDecisionDraft,
    FindingDecisionKind,
    stable_finding_id,
)
from src.modules.hitl.domain.finding_source_membership import risk_source_item_id

_RISK = {
    "title": "14 day rectification",
    "description": "Contractor cost of rectification within 14 days",
    "category": "QUALITY",
    "severity": "MEDIUM",
}
_PAYLOAD = {"extracted_risks": [_RISK]}
_SOURCE_ID = risk_source_item_id(_RISK)


class _Rows:
    def __init__(self, row):
        self.row = row

    def mappings(self):
        return self

    def first(self):
        return self.row


class _Session:
    def __init__(self, *responses):
        self.rows = iter(responses)
        self.calls = []

    async def execute(self, statement, bindings):
        self.calls.append((str(statement), bindings))
        return _Rows(next(self.rows))


def _draft():
    identity = CandidateReviewIdentity(
        tenant_id=uuid4(),
        review_row_id=uuid4(),
        document_id=uuid4(),
        document_revision_id=uuid4(),
        artifact_id=uuid4(),
        artifact_version=2,
        artifact_hash=artifact_digest(_PAYLOAD),
        generation=3,
        fencing_token=10,
        thread_id="document:example:g3:f10:analysis",
        checkpoint_id="checkpoint-1",
    )
    return FindingDecisionDraft(
        candidate=identity,
        finding_id=stable_finding_id(
            identity, FindingDecisionKind.RISK, source_item_id=_SOURCE_ID, ordinal=0
        ),
        finding_kind=FindingDecisionKind.RISK,
        action=FindingDecisionAction.CONFIRMED,
        reviewer_id="authenticated-human",
        expected_ledger_revision=0,
    )


def _locked(draft):
    c = draft.candidate
    return {
        "id": c.review_row_id,
        "project_id": uuid4(),
        "document_id": c.document_id,
        "thread_id": c.thread_id,
        "checkpoint_id": c.checkpoint_id,
        "lineage_generation": c.generation,
        "lineage_fencing_token": c.fencing_token,
        "review_metadata": {
            "trust_candidate_required": True,
            "candidate_binding": {
                "artifact_id": str(c.artifact_id),
                "document_id": str(c.document_id),
                "artifact_version": c.artifact_version,
                "artifact_hash": c.artifact_hash,
            },
        },
    }


@pytest.mark.asyncio
async def test_refuses_wrong_authenticated_tenant_reviewer_or_source_without_db_access():
    draft = _draft()
    for overrides in (
        {"tenant_id": uuid4()},
        {"authenticated_reviewer_id": "impersonator"},
        {"source_item_id": "wrong-risk"},
    ):
        session = _Session()
        args = {
            "tenant_id": draft.candidate.tenant_id,
            "authenticated_reviewer_id": draft.reviewer_id,
            "source_item_id": _SOURCE_ID,
            "ordinal": 0,
            "idempotency_key": "request-12345",
            "draft": draft,
        }
        args.update(overrides)
        with pytest.raises(FindingDecisionIdentityError):
            await FindingDecisionLedgerWriter(session).record(**args)
        assert session.calls == []


@pytest.mark.asyncio
async def test_new_decision_checks_row_lock_then_appends_one_provisional_event():
    draft = _draft()
    event_id = uuid4()
    session = _Session(
        _locked(draft),
        {"payload": _PAYLOAD},
        None,  # existing idempotency key
        {"ledger_revision": 0},
        {"event_id": event_id, "ledger_revision": 1},
    )
    receipt = await FindingDecisionLedgerWriter(session).record(
        tenant_id=draft.candidate.tenant_id,
        authenticated_reviewer_id=draft.reviewer_id,
        source_item_id=_SOURCE_ID,
        ordinal=0,
        idempotency_key="request-12345",
        draft=draft,
    )
    assert receipt.event_id == event_id
    assert receipt.ledger_revision == 1
    assert receipt.replayed is False
    assert len(session.calls) == 5
    assert "FOR UPDATE" in session.calls[0][0]
    assert "INSERT INTO public.hitl_finding_decisions" in session.calls[-1][0]
    assert "approve" not in session.calls[-1][0].lower()
    assert "trusted" not in session.calls[-1][0].lower()


@pytest.mark.asyncio
async def test_stale_ledger_revision_fails_before_any_insert():
    draft = _draft()
    session = _Session(
        _locked(draft),
        {"payload": _PAYLOAD},
        None,
        {"ledger_revision": 4},
    )
    with pytest.raises(FindingDecisionRevisionConflict):
        await FindingDecisionLedgerWriter(session).record(
            tenant_id=draft.candidate.tenant_id,
            authenticated_reviewer_id=draft.reviewer_id,
            source_item_id=_SOURCE_ID,
            ordinal=0,
            idempotency_key="request-12345",
            draft=draft,
        )
    assert len(session.calls) == 4
    assert all("INSERT INTO" not in sql for sql, _ in session.calls)


@pytest.mark.asyncio
async def test_same_idempotency_key_replays_only_exact_same_event():
    draft = _draft()
    existing = {
        "event_id": uuid4(),
        "ledger_revision": 1,
        "tenant_id": draft.candidate.tenant_id,
        "review_row_id": draft.candidate.review_row_id,
        "document_id": draft.candidate.document_id,
        "document_revision_id": draft.candidate.document_revision_id,
        "artifact_id": draft.candidate.artifact_id,
        "artifact_version": draft.candidate.artifact_version,
        "artifact_hash": draft.candidate.artifact_hash,
        "generation": draft.candidate.generation,
        "fencing_token": draft.candidate.fencing_token,
        "thread_id": draft.candidate.thread_id,
        "checkpoint_id": draft.candidate.checkpoint_id,
        "finding_id": draft.finding_id,
        "source_item_id": _SOURCE_ID,
        "source_ordinal": 0,
        "finding_kind": draft.finding_kind.value,
        "action": draft.action.value,
        "reviewer_id": draft.reviewer_id,
        "reason": draft.reason,
        "proposed_text": draft.proposed_text,
        "expected_ledger_revision": draft.expected_ledger_revision,
    }
    params = {
        "tenant_id": draft.candidate.tenant_id,
        "authenticated_reviewer_id": draft.reviewer_id,
        "source_item_id": _SOURCE_ID,
        "ordinal": 0,
        "idempotency_key": "request-12345",
        "draft": draft,
    }
    session = _Session(_locked(draft), {"payload": _PAYLOAD}, existing)
    receipt = await FindingDecisionLedgerWriter(session).record(**params)
    assert receipt.replayed is True
    assert receipt.event_id == existing["event_id"]
    assert len(session.calls) == 3

    session = _Session(
        _locked(draft),
        {"payload": _PAYLOAD},
        {**existing, "action": "DISMISSED"},
    )
    with pytest.raises(FindingDecisionIdempotencyConflict):
        await FindingDecisionLedgerWriter(session).record(**params)
    assert len(session.calls) == 3


@pytest.mark.asyncio
async def test_missing_review_row_does_not_write():
    draft = _draft()
    session = _Session(None)
    with pytest.raises(FindingDecisionIdentityError):
        await FindingDecisionLedgerWriter(session).record(
            tenant_id=draft.candidate.tenant_id,
            authenticated_reviewer_id=draft.reviewer_id,
            source_item_id=_SOURCE_ID,
            ordinal=0,
            idempotency_key="request-12345",
            draft=draft,
        )
    assert len(session.calls) == 1


@pytest.mark.asyncio
async def test_stale_candidate_rebind_fails_closed_even_for_identical_replay():
    draft = _draft()
    row = _locked(draft)
    row["review_metadata"]["candidate_binding"]["artifact_hash"] = "f" * 64
    session = _Session(row)
    with pytest.raises(FindingDecisionIdentityError):
        await FindingDecisionLedgerWriter(session).record(
            tenant_id=draft.candidate.tenant_id,
            authenticated_reviewer_id=draft.reviewer_id,
            source_item_id=_SOURCE_ID,
            ordinal=0,
            idempotency_key="request-12345",
            draft=draft,
        )
    assert len(session.calls) == 1

@pytest.mark.asyncio
async def test_stale_fence_or_unbound_candidate_does_not_record_a_review_event():
    draft = _draft()
    for changed in ("fence", "binding", "checkpoint"):
        row = _locked(draft)
        if changed == "fence":
            row["lineage_fencing_token"] += 1
        elif changed == "binding":
            row["review_metadata"]["candidate_binding"] = None
        else:
            row["checkpoint_id"] = "rebound-checkpoint"
        session = _Session(row)
        with pytest.raises(FindingDecisionIdentityError):
            await FindingDecisionLedgerWriter(session).record(
                tenant_id=draft.candidate.tenant_id,
                authenticated_reviewer_id=draft.reviewer_id,
                source_item_id=_SOURCE_ID,
                ordinal=0,
                idempotency_key="request-12345",
                draft=draft,
            )
        assert len(session.calls) == 1


@pytest.mark.asyncio
async def test_candidate_source_query_is_revision_fence_hash_and_proposed_scoped():
    draft = _draft()
    session = _Session(_locked(draft), {"payload": _PAYLOAD}, None,
                       {"ledger_revision": 0}, {"event_id": uuid4(), "ledger_revision": 1})
    await FindingDecisionLedgerWriter(session).record(
        tenant_id=draft.candidate.tenant_id,
        authenticated_reviewer_id=draft.reviewer_id,
        source_item_id=_SOURCE_ID,
        ordinal=0,
        idempotency_key="request-12345",
        draft=draft,
    )
    source_query, params = session.calls[1]
    assert "public.document_artifacts" in source_query
    assert "document_processing_operations" in source_query
    assert "proposed" in source_query
    assert params["revision_id"] == draft.candidate.document_revision_id
    assert params["artifact_hash"] == draft.candidate.artifact_hash
    assert params["fencing_token"] == draft.candidate.fencing_token


@pytest.mark.asyncio
async def test_stale_or_missing_candidate_cannot_pass_membership_gate():
    draft = _draft()
    for candidate in (
        None,
        {"payload": {"extracted_risks": []}},
        {"payload": {"extracted_risks": [{**_RISK, "severity": "LOW"}]}},
    ):
        session = _Session(_locked(draft), candidate)
        with pytest.raises(FindingDecisionIdentityError):
            await FindingDecisionLedgerWriter(session).record(
                tenant_id=draft.candidate.tenant_id,
                authenticated_reviewer_id=draft.reviewer_id,
                source_item_id=_SOURCE_ID,
                ordinal=0,
                idempotency_key="request-12345",
                draft=draft,
            )
        assert len(session.calls) == 2


@pytest.mark.asyncio
async def test_untyped_critique_observation_cannot_be_written_as_bound_risk():
    draft = _draft()
    critique = draft.model_copy(update={
        "finding_kind": FindingDecisionKind.CRITIQUE,
        "finding_id": stable_finding_id(
            draft.candidate, FindingDecisionKind.CRITIQUE,
            source_item_id=_SOURCE_ID, ordinal=0,
        ),
    })
    session = _Session()
    with pytest.raises(FindingDecisionIdentityError):
        await FindingDecisionLedgerWriter(session).record(
            tenant_id=critique.candidate.tenant_id,
            authenticated_reviewer_id=critique.reviewer_id,
            source_item_id=_SOURCE_ID,
            ordinal=0,
            idempotency_key="request-12345",
            draft=critique,
        )
    assert session.calls == []


@pytest.mark.asyncio
async def test_human_classification_is_appended_separately_from_evidence():
    import json

    from src.modules.hitl.domain.finding_decision import FindingClassification

    draft = _draft().model_copy(update={
        "classification": FindingClassification(severity="HIGH", dimension="TIME"),
        "reason": "Reviewer reassessed impact",
    })
    event_id = uuid4()
    locked = _locked(draft)
    locked["review_metadata"]["evidence_refs"] = [{"quote": "14 days", "page": 2}]
    session = _Session(
        locked, {"payload": _PAYLOAD}, None, {"ledger_revision": 0},
        {"event_id": event_id, "ledger_revision": 1}, {"id": draft.candidate.review_row_id},
    )
    receipt = await FindingDecisionLedgerWriter(session).record(
        tenant_id=draft.candidate.tenant_id, authenticated_reviewer_id=draft.reviewer_id,
        source_item_id=_SOURCE_ID, ordinal=0, idempotency_key="classified-decision-123", draft=draft,
    )
    assert receipt.event_id == event_id and not receipt.replayed
    sql, bindings = session.calls[-1]
    assert "UPDATE public.review_items" in sql and "evidence_refs" not in sql
    assert str(bindings["event_id"]) == str(event_id)
    assert json.loads(bindings["classification"]) == {"severity": "HIGH", "dimension": "TIME"}
    assert "UPDATE public.document_artifacts" not in " ".join(q for q, _ in session.calls)
    assert locked["review_metadata"]["evidence_refs"] == [{"quote": "14 days", "page": 2}]
    assert artifact_digest(_PAYLOAD) == draft.candidate.artifact_hash


@pytest.mark.asyncio
async def test_classification_is_part_of_idempotent_replay():
    from src.modules.hitl.adapters.persistence.finding_decision_writer import _binding
    from src.modules.hitl.domain.finding_decision import FindingClassification

    draft = _draft().model_copy(update={
        "classification": FindingClassification(severity="HIGH"), "reason": "Reassessment",
    })
    event_id = uuid4()
    existing = {**_binding(draft), "event_id": event_id, "ledger_revision": 1,
                "source_item_id": _SOURCE_ID, "source_ordinal": 0}
    locked = _locked(draft)
    locked["review_metadata"]["finding_decision_classification"] = {
        str(event_id): {"severity": "HIGH", "dimension": None},
    }
    args = {"tenant_id": draft.candidate.tenant_id, "authenticated_reviewer_id": draft.reviewer_id,
                "source_item_id": _SOURCE_ID, "ordinal": 0, "idempotency_key": "classified-decision-123"}
    session = _Session(locked, {"payload": _PAYLOAD}, existing)
    receipt = await FindingDecisionLedgerWriter(session).record(draft=draft, **args)
    assert receipt.replayed and len(session.calls) == 3
    for changed in (None, FindingClassification(severity="LOW")):
        session = _Session(locked, {"payload": _PAYLOAD}, existing)
        with pytest.raises(FindingDecisionIdempotencyConflict):
            await FindingDecisionLedgerWriter(session).record(
                draft=draft.model_copy(update={"classification": changed}), **args,
            )
        assert len(session.calls) == 3
