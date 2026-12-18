"""NEW focal tests: the exact 16-field N2 pin (before any run) in the GET, and retained consumption evidence.

Real: policy pin parser, router GET, UploadDocumentUseCase (INITIAL), the revision.ingested factory, the claim SQL text.
TEST IO only. Nothing here certifies PostgreSQL behaviour: no fixture, migration text or GUC is physical proof.
"""
from __future__ import annotations

from tests.unit.analysis import _offline_guard

_offline_guard.install()

from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from uuid import uuid4  # noqa: E402

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from src.analysis.application.n4_only_pilot_policy import (  # noqa: E402
    N2_PIN_FIELDS,
    N4OnlyInitialAlreadyConsumed,
    N4OnlyPilotDenied,
    initial_n2_pin,
    initial_run_binding,
)
from src.documents.application.n4_initial_claim import AdvisoryLockInitialClaim  # noqa: E402
from src.documents.domain.models import DocumentType  # noqa: E402
from src.temporal.domain.document_revision import DocumentRevision  # noqa: E402
from src.temporal.domain.revision_event_factory import build_revision_ingested_event  # noqa: E402
from tests.unit.analysis.test_n4_initial_claim_and_exact_get import ClaimSession  # noqa: E402
from tests.unit.analysis.test_n4_initial_intake import (  # noqa: E402
    PROJECT,
    SHA,
    TENANT,
    USER,
    Harness,
    scope,  # noqa: F401  (fixture re-export)
)
from tests.unit.analysis.test_n4_initial_trigger_readback import (  # noqa: E402
    FENCE,
    FINDINGS,
    N2_DIGEST,
    RUN_ID,
    Session,
    _get,
    _pin,
    _read_doc,
    _run_row,
)

API = Path(__file__).resolve().parents[3]


def _parse(scope_, doc, *, binding=True, **pin_over):
    doc2, rev = _read_doc(scope_, binding=binding)
    marker = doc2.document_metadata["n4_only_pilot"]
    marker["n2_projection"] = _pin(scope_, doc2, rev, **pin_over)
    return initial_n2_pin(
        marker, scope=scope_, tenant_id=TENANT, project_id=PROJECT, document_id=doc2.id,
        binding=initial_run_binding(marker),
    )


# ------------------------------------------------------------------ the pin ----
def test_the_pin_has_exactly_the_sixteen_contract_fields(scope):  # noqa: F811
    assert N2_PIN_FIELDS == (
        "actor_id", "scope_digest", "tenant_id", "project_id", "document_id", "document_revision_id", "generation",
        "attempt_id", "fencing_token", "raw_pdf_sha256", "parsed_text_sha256", "projection_sha256", "total_windows",
        "max_context_chars", "overlap_chars", "window_plan_sha256",
    ) and len(N2_PIN_FIELDS) == 16
    pin = _parse(scope, None)
    assert pin.projection_sha256 == N2_DIGEST and pin.total_windows == 7 and pin.raw_pdf_sha256 == SHA


@pytest.mark.parametrize("missing", N2_PIN_FIELDS)
def test_a_pin_missing_any_field_is_denied(scope, missing):  # noqa: F811
    doc, rev = _read_doc(scope)
    marker = doc.document_metadata["n4_only_pilot"]
    marker["n2_projection"] = {k: v for k, v in _pin(scope, doc, rev).items() if k != missing}
    with pytest.raises(N4OnlyPilotDenied, match="exactly the 16"):
        initial_n2_pin(marker, scope=scope, tenant_id=TENANT, project_id=PROJECT, document_id=doc.id, binding=None)


@pytest.mark.parametrize("shape", [
    {"sha256": N2_DIGEST, "window_count": 7, "run_id": str(RUN_ID), "fencing_token": FENCE, "document_revision_id": "x"},  # old 5-field credit
    "x", [], None,
])
def test_neither_extra_fields_nor_the_old_five_field_shape_nor_non_objects_are_accepted(scope, shape):  # noqa: F811
    doc, rev = _read_doc(scope)
    marker = doc.document_metadata["n4_only_pilot"]
    marker["n2_projection"] = shape
    with pytest.raises(N4OnlyPilotDenied):
        initial_n2_pin(marker, scope=scope, tenant_id=TENANT, project_id=PROJECT, document_id=doc.id, binding=None)
    marker["n2_projection"] = {**_pin(scope, doc, rev), "run_id": str(RUN_ID)}  # a 17th field (an anticipated run) is refused
    with pytest.raises(N4OnlyPilotDenied):
        initial_n2_pin(marker, scope=scope, tenant_id=TENANT, project_id=PROJECT, document_id=doc.id, binding=None)


@pytest.mark.parametrize("over", [
    {"actor_id": str(uuid4())}, {"scope_digest": "0" * 64}, {"tenant_id": str(uuid4())}, {"project_id": str(uuid4())},
    {"document_id": str(uuid4())}, {"document_revision_id": str(uuid4())}, {"raw_pdf_sha256": "0" * 64},
    {"generation": 2}, {"generation": 0}, {"generation": True}, {"attempt_id": "nope"}, {"attempt_id": str(uuid4()).upper()},
    {"fencing_token": 0}, {"fencing_token": True}, {"fencing_token": "3"},
    {"parsed_text_sha256": SHA}, {"projection_sha256": SHA}, {"window_plan_sha256": SHA},  # a digest equal to the raw PDF SHA
    {"parsed_text_sha256": "xyz"}, {"projection_sha256": N2_DIGEST.upper()}, {"window_plan_sha256": None},
    {"total_windows": 0}, {"total_windows": 65}, {"total_windows": True}, {"total_windows": "7"}, {"total_windows": 23 + 100},
    {"max_context_chars": 0}, {"max_context_chars": 2_000_001}, {"max_context_chars": True},
    {"overlap_chars": -1}, {"overlap_chars": 12000}, {"overlap_chars": 13000}, {"overlap_chars": True},
])
def test_every_pin_field_is_authenticated_or_range_checked(scope, over):  # noqa: F811
    with pytest.raises(N4OnlyPilotDenied):
        _parse(scope, None, **over)


def test_the_pin_fence_must_equal_the_nested_run_binding_fence(scope):  # noqa: F811
    with pytest.raises(N4OnlyPilotDenied, match="fence"):
        _parse(scope, None, fencing_token=FENCE + 1)  # binding says FENCE


def test_a_pin_can_exist_without_any_run_binding(scope):  # noqa: F811
    assert _parse(scope, None, binding=False).fencing_token == FENCE  # written BEFORE run and reservation


# ------------------------------------------------------------------- the GET ----
@pytest.mark.asyncio
async def test_a_pin_without_a_run_is_not_run_and_not_terminal_and_never_queries_ledger(scope):  # noqa: F811
    doc, _ = _read_doc(scope, binding=False, parsed=True)
    session = Session(run=_run_row())
    out = await _get(doc, session)
    assert out["status"] == "NOT_RUN" and out["terminal"] is False and out["findings"] == []
    assert out["n2_pin"]["projection_sha256"] == N2_DIGEST and out["n2_pin"]["total_windows"] == 7
    assert "run_id" not in out and session.statements == []  # the pin is a plan, not a result: no run is inferred


@pytest.mark.asyncio
async def test_queued_without_pin_or_run_is_also_not_run(scope):  # noqa: F811
    doc, _ = _read_doc(scope, binding=False, projection=False, parsed=False)
    out = await _get(doc, Session())
    assert out["status"] == "NOT_RUN" and out["terminal"] is False and "n2_pin" not in out


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["PARTIAL_UNASSESSED", "PROPOSED_N12_UNASSESSED", "NO_FINDINGS_UNASSESSED"])
async def test_a_pin_without_a_run_in_any_later_state_is_a_hold_not_a_result(scope, state):  # noqa: F811
    doc, _ = _read_doc(scope, binding=False, state=state)
    session = Session(run=_run_row())
    with pytest.raises(HTTPException) as exc:
        await _get(doc, session)
    assert exc.value.status_code == 409 and "HOLD" in str(exc.value.detail) and session.statements == []


@pytest.mark.asyncio
async def test_a_run_without_a_pin_is_a_hold_and_the_run_is_not_queried(scope):  # noqa: F811
    doc, _ = _read_doc(scope, projection=False)
    session = Session(run=_run_row())
    with pytest.raises(HTTPException) as exc:
        await _get(doc, session)
    assert exc.value.status_code == 409 and "pin" in str(exc.value.detail) and session.statements == []


@pytest.mark.asyncio
async def test_the_exact_run_matching_the_pin_is_the_only_completed_path(scope):  # noqa: F811
    doc, rev = _read_doc(scope)
    session = Session(run=_run_row(), findings=FINDINGS, count=1)
    out = await _get(doc, session)
    assert out["status"] == "COMPLETE" and out["run_id"] == str(RUN_ID) and out["fencing_token"] == FENCE
    assert out["n2_projection_sha256"] == N2_DIGEST != out["raw_source_sha256"] == SHA
    assert out["n2_window_count"] == 7 and out["n2_pin"]["window_plan_sha256"] == "22" * 32
    sql, params = next((s, p) for s, p in session.statements if "n4_extraction_runs" in s)
    assert "ORDER BY" not in sql and "LIMIT" not in sql and params["fence"] == FENCE and params["run_id"] == str(RUN_ID)


@pytest.mark.asyncio
@pytest.mark.parametrize("run_override", [
    {"source_sha256": "cd" * 32}, {"source_sha256": SHA}, {"total_windows": 23}, {"total_windows": 8},
    {"fencing_token": FENCE + 1},
])
async def test_any_run_pin_contradiction_is_never_completed_and_reads_no_findings(scope, run_override):  # noqa: F811
    doc, _ = _read_doc(scope)
    session = Session(run=_run_row(**run_override), findings=FINDINGS, count=1)
    with pytest.raises(HTTPException) as exc:
        await _get(doc, session)
    assert exc.value.status_code == 409 and "CONTRADICTION" in str(exc.value.detail)
    assert not any("n4_candidate_findings" in s for s, _ in session.statements)


@pytest.mark.asyncio
@pytest.mark.parametrize("over", [
    {"actor_id": str(uuid4())}, {"tenant_id": str(uuid4())}, {"project_id": str(uuid4())}, {"document_id": str(uuid4())},
    {"document_revision_id": str(uuid4())}, {"scope_digest": "0" * 64}, {"raw_pdf_sha256": "0" * 64},
    {"fencing_token": FENCE + 1},
])
async def test_a_foreign_pin_is_denied_before_any_sql(scope, over):  # noqa: F811
    doc, rev = _read_doc(scope)
    doc.document_metadata["n4_only_pilot"]["n2_projection"] = _pin(scope, doc, rev, **over)
    session = Session(run=_run_row())
    with pytest.raises(HTTPException) as exc:
        await _get(doc, session)
    assert exc.value.status_code == 404 and session.statements == []


@pytest.mark.asyncio
async def test_a_partial_state_with_an_exact_matching_run_is_preserved(scope):  # noqa: F811
    doc, _ = _read_doc(scope, state="PARTIAL_UNASSESSED")
    out = await _get(doc, Session(run=_run_row(status="PARTIAL"), findings=FINDINGS, count=1))
    assert out["status"] == "PARTIAL_UNASSESSED" and out["pilot_status"] == "PARTIAL_UNASSESSED"
    assert out["n12_status"] == "UNASSESSED" and out["trusted"] is False


# ------------------------------------------------------------- retention ----
def _revision():
    return DocumentRevision(
        revision_id=uuid4(), document_id=uuid4(), project_id=PROJECT, tenant_id=TENANT, rev_no=1,
        parent_revision_id=None, blob_hash=SHA, blob_key="k", valid_from=__import__("datetime").datetime(2026, 1, 1),
        created_at=__import__("datetime").datetime(2026, 1, 1),
    )


def test_the_factory_payload_is_unchanged_by_default_and_gains_one_namespaced_key_only_when_asked():
    rev = _revision()
    common = {"document_id": rev.document_id, "project_id": PROJECT, "tenant_id": TENANT, "revision": rev, "filename": "a.pdf", "actor": "u"}
    plain = build_revision_ingested_event(**common)
    assert plain.payload == {"document_id": str(rev.document_id), "revision_id": str(rev.revision_id), "rev_no": 1,
                             "blob_hash": SHA, "filename": "a.pdf"}  # normal/re-upload events: byte-for-byte as before
    retained = build_revision_ingested_event(**common, n4_only_initial_scope_digest="a" * 64)
    assert retained.event_type == "revision.ingested" and retained.source_revision_id == rev.revision_id
    assert retained.payload == {**plain.payload, "n4_only_initial": {"scope_digest": "a" * 64}}


@pytest.mark.asyncio
async def test_the_initial_intake_retains_the_scope_digest_in_its_one_existing_event_before_the_single_commit(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)
    document = await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                                        user_id=USER, tenant_id=TENANT, n4_only_initial=scope)
    assert len(h.events.events) == 1  # no separate consumption event
    event = h.events.events[0]
    assert event.event_type == "revision.ingested" and event.payload["n4_only_initial"] == {"scope_digest": scope.digest}
    assert event.payload["document_id"] == str(document.id) and event.source_revision_id == h.revs.revisions[0].revision_id
    assert h.log[-3:] == ["rev.append", "event.append", "commit"]  # same transaction, before the only commit


@pytest.mark.asyncio
async def test_normal_and_reupload_events_never_carry_the_retention_key(monkeypatch):
    h = Harness(monkeypatch, claim=None)
    await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                             user_id=USER, tenant_id=TENANT)
    assert "n4_only_initial" not in h.events.events[0].payload


@pytest.mark.asyncio
async def test_no_database_access_happens_after_the_commit_and_the_document_is_complete_in_memory(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)

    async def forbidden(*_a, **_k):
        raise AssertionError("a post-commit DB access would run without the SET LOCAL tenant context")

    h.docs.refresh = forbidden
    document = await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                                        user_id=USER, tenant_id=TENANT, n4_only_initial=scope)
    assert document.created_at is not None and document.updated_at is not None
    assert h.log[-1] == "commit"  # nothing touched the repositories after the one commit


class EvidenceBackedClaim:
    """TEST double mirroring the claim predicate: spent if a document marker OR a retained event carries the digest."""

    def __init__(self, h: Harness) -> None:
        self.h = h
        self.held: set[tuple] = set()
        self.calls = []

    async def claim(self, *, tenant_id, project_id, scope_digest):
        self.calls.append(scope_digest)
        for d in self.h.docs.docs.values():
            m = (d.document_metadata or {}).get("n4_only_pilot")
            if isinstance(m, dict) and m.get("scope_kind") == "INITIAL" and m.get("scope_digest") == scope_digest:
                return False
        for e in self.h.events.events:
            if (e.tenant_id == tenant_id and e.project_id == project_id and e.event_type == "revision.ingested"
                    and (e.payload.get("n4_only_initial") or {}).get("scope_digest") == scope_digest):
                return False
        return True


@pytest.mark.asyncio
async def test_the_retained_event_keeps_the_scope_spent_even_after_the_document_row_is_gone(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)
    h.use_case.initial_claim = EvidenceBackedClaim(h)
    first = await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                                     user_id=USER, tenant_id=TENANT, n4_only_initial=scope)
    h.docs.docs.pop(first.id)  # a privileged removal of the document row (and with it the marker)
    with pytest.raises(N4OnlyInitialAlreadyConsumed):
        await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                                 user_id=USER, tenant_id=TENANT, n4_only_initial=scope)
    assert len(h.events.events) == 1  # the event is the only record left; no second intake happened


@pytest.mark.asyncio
async def test_unrelated_events_and_other_scopes_do_not_spend_this_scope(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)
    h.use_case.initial_claim = EvidenceBackedClaim(h)
    rev = _revision()
    common = {"document_id": rev.document_id, "project_id": PROJECT, "tenant_id": TENANT, "revision": rev, "filename": "a.pdf", "actor": "u"}
    h.events.events.append(build_revision_ingested_event(**common))  # a normal upload's event
    h.events.events.append(build_revision_ingested_event(**common, n4_only_initial_scope_digest="9" * 64))  # another scope
    other_project = build_revision_ingested_event(**{**common, "project_id": uuid4()}, n4_only_initial_scope_digest=scope.digest)
    h.events.events.append(other_project)  # same digest in another project
    document = await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                                        user_id=USER, tenant_id=TENANT, n4_only_initial=scope)
    assert document.document_metadata["n4_only_pilot"]["scope_kind"] == "INITIAL"


@pytest.mark.asyncio
async def test_the_claim_sql_checks_marker_and_retained_event_with_one_exact_statement(scope):  # noqa: F811
    session = ClaimSession()
    await AdvisoryLockInitialClaim(session).claim(tenant_id=TENANT, project_id=PROJECT, scope_digest=scope.digest)
    sql, params = session.statements[2]
    assert sql.count("SELECT 1 FROM") == 3 and "UNION ALL" in sql and sql.count("LIMIT 1") == 1
    assert "FROM documents" in sql and "FROM project_events" in sql
    assert "event_type = 'revision.ingested'" in sql and "payload -> 'n4_only_initial' ->> 'scope_digest' = :digest" in sql
    assert "tenant_id = CAST(:tenant AS uuid)" in sql and "project_id = CAST(:project AS uuid)" in sql
    assert not any(w in sql for w in ("OFFSET", "ORDER BY", "INSERT", "UPDATE", "DELETE", "CREATE"))  # read-only, no scan
    assert params == {"tenant": str(TENANT), "project": str(PROJECT), "kind": "INITIAL", "digest": scope.digest}


def test_source_assumption_pin_the_event_log_is_append_only_by_migration_text():
    """NOT physical proof: records the source assumption this retention relies on, so a change to it is noticed."""
    text = (API / "alembic/versions/20260614_0001_add_project_events.py").read_text()
    assert "trg_project_events_immutable" in text and "BEFORE UPDATE OR DELETE ON project_events" in text
    assert "RAISE EXCEPTION 'project_events is append-only'" in text
    assert "ON DELETE SET NULL" in text  # the revision FK action is itself an UPDATE of the event row
    assert SimpleNamespace  # (keeps the import used)
