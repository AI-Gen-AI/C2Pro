"""INITIAL N4-only: trigger -> dispatch, exact readback, one-shot exclusion. Offline, real owners, TEST IO only.

Real: scope policy, TriggerDocumentAnalysisUseCase, UploadDocumentUseCase, router endpoints (called directly).
TEST IO: repositories/sessions, Celery tasks, storage, broker. The offline guard blocks network, subprocess, pip and
model auto-download from the start of the run (loaded as a pytest plugin and, idempotently, here).
"""
from __future__ import annotations

from tests.unit.analysis import _offline_guard

_offline_guard.install()

import asyncio  # noqa: E402
import subprocess  # noqa: E402
from datetime import UTC, datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from uuid import UUID, uuid4  # noqa: E402

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from src.analysis.application import n4_only_pilot_policy as policy  # noqa: E402
from src.analysis.application.n4_only_pilot_policy import (  # noqa: E402
    N4OnlyInitialAlreadyConsumed,
    N4OnlyInitialScope,
    N4OnlyPilotDenied,
    N4OnlyPilotScope,
    initial_marker,
    pilot_marker,
)
from src.documents.application.trigger_document_analysis_use_case import (  # noqa: E402
    TriggerDocumentAnalysisUseCase,
)
from src.documents.domain.models import Document, DocumentStatus, DocumentType  # noqa: E402
from tests.unit.analysis.test_n4_initial_intake import (  # noqa: E402
    ENV,
    INITIAL_ENV,
    PDF,
    PROJECT,
    SHA,
    TENANT,
    USER,
    FakeClaimOwner,
    Harness,
    _env,
    scope,  # noqa: F401  (fixture re-export)
)

N2_DIGEST = "ab" * 32  # the N2 model-safe projection digest: deliberately different from the raw PDF SHA
RUN_ID = UUID("77777777-7777-4777-8777-777777777777")


def _router():
    from src.documents.adapters.http import router as r
    return r


# ----------------------------------------------------------- offline guard ----
def test_offline_guard_is_active_and_blocks_network_subprocess_pip_and_download():
    assert _offline_guard.ACTIVE
    import os
    import socket
    import urllib.request

    for attempt in (
        lambda: socket.create_connection(("example.invalid", 443)),
        lambda: subprocess.run(["pip", "download", "en_core_web_sm"], check=False),
        lambda: subprocess.Popen(["python", "-m", "spacy", "download", "en_core_web_sm"]),
        lambda: os.system("pip --version"),
        lambda: urllib.request.urlopen("https://example.invalid/model.whl"),
    ):
        with pytest.raises(AssertionError, match="offline guard"):
            attempt()


# ------------------------------------------------------------------ trigger ----
class TrigRepo:
    def __init__(self, document: Document) -> None:
        self.document = document

    async def get_by_id(self, tenant_id, document_id):
        return self.document if document_id == self.document.id and tenant_id == self.document.tenant_id else None

    async def get_by_id_internal(self, document_id):
        return self.document if document_id == self.document.id else None

    async def get_project_tenant_id(self, project_id):
        return self.document.tenant_id


class CeleryTask:
    def __init__(self, name: str) -> None:
        self.name, self.calls = name, []

    def apply_async(self, kwargs, queue):
        self.calls.append({"kwargs": dict(kwargs), "queue": queue})
        return SimpleNamespace(id=f"{self.name}-1")


def _doc(marker=None, *, file_hash: str | None = SHA, created_by: UUID | None = USER, project_id=PROJECT,
         tenant_id=TENANT, status=DocumentStatus.PARSED, column_hash: object = "same") -> Document:
    metadata: dict = {}
    if file_hash is not None:
        metadata["file_hash"] = file_hash
    if marker is not None:
        metadata["n4_only_pilot"] = marker
    return Document(
        id=uuid4(), project_id=project_id, tenant_id=tenant_id, document_type=DocumentType.CONTRACT,
        filename="TEST.pdf", upload_status=status, created_by=created_by, document_metadata=metadata,
        file_hash=file_hash if column_hash == "same" else column_hash,  # type: ignore[arg-type]
    )


@pytest.fixture
def tasks(monkeypatch):
    n4 = CeleryTask("n4-only")
    general = CeleryTask("general")
    monkeypatch.setattr("src.core.tasks.ingestion_tasks.process_document_n4_only_pilot_async", n4)
    return n4, general


async def _trigger(doc: Document, general: CeleryTask, *, generation: int | None = 1, tenant_id=TENANT):
    return await TriggerDocumentAnalysisUseCase(
        document_repository=TrigRepo(doc), analysis_task=general,
    ).execute(document_id=doc.id, tenant_id=tenant_id, generation=generation)


def _initial_doc(scope_, **over) -> Document:
    doc = _doc(**over)
    doc.document_metadata["n4_only_pilot"] = initial_marker(scope_, document_id=doc.id, revision_id=uuid4())
    return doc


@pytest.mark.asyncio
async def test_initial_marker_dispatches_only_the_n4_only_worker_with_the_exact_genesis_generation(scope, tasks):  # noqa: F811
    n4, general = tasks
    doc = _initial_doc(scope)
    result = await _trigger(doc, general)
    assert result["task_name"] == "n4-only" and result["queue"] == "document_parsing"
    assert n4.calls == [{"kwargs": {"tenant_id": str(TENANT), "document_id": str(doc.id), "generation": 1},
                         "queue": "document_parsing"}]
    assert general.calls == []  # no general/N12 fallback


@pytest.mark.asyncio
@pytest.mark.parametrize("label,generation,over", [
    ("no pinned generation", None, {}),
    ("generation 2", 2, {}), ("generation 0", 0, {}),
    ("another actor created it", 1, {"created_by": uuid4()}),
    ("creator unknown", 1, {"created_by": None}),
    ("raw sha differs", 1, {"file_hash": "0" * 64}),
    ("raw sha missing", 1, {"file_hash": None}),
    ("LV repro: column empty although metadata is right", 1, {"column_hash": None}),
    ("column differs from the right metadata", 1, {"column_hash": "0" * 64}),
    ("column right but metadata differs", 1, {"file_hash": "0" * 64, "column_hash": SHA}),
    ("document in another project", 1, {"project_id": uuid4()}),
])
async def test_initial_trigger_denies_every_mismatch_without_any_fallback(scope, tasks, label, generation, over):  # noqa: F811
    n4, general = tasks
    doc = _initial_doc(scope, **over)
    with pytest.raises((N4OnlyPilotDenied, ValueError)):
        await _trigger(doc, general, generation=generation)
    assert n4.calls == [] and general.calls == [], label


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", [
    {"scope_digest": "0" * 64}, {"source_sha256": "0" * 64}, {"revision_id": "not-a-uuid"},
    {"document_id": str(uuid4())}, {"state": "DONE"}, {"generation": 2}, {"scope_kind": "RETRY"}, {"scope_kind": None},
])
async def test_initial_trigger_denies_a_tampered_marker(scope, tasks, mutation):  # noqa: F811
    n4, general = tasks
    doc = _initial_doc(scope)
    doc.document_metadata["n4_only_pilot"] = {**doc.document_metadata["n4_only_pilot"], **mutation}
    with pytest.raises((N4OnlyPilotDenied, ValueError)):
        await _trigger(doc, general)
    assert n4.calls == [] and general.calls == []


@pytest.mark.asyncio
async def test_initial_trigger_denies_when_the_scope_is_absent_or_expired_or_the_tenant_differs(monkeypatch, scope, tasks):  # noqa: F811
    n4, general = tasks
    doc = _initial_doc(scope)
    with pytest.raises(ValueError, match="not found or access denied"):  # a foreign tenant cannot even load it
        await _trigger(doc, general, tenant_id=uuid4())
    monkeypatch.setenv(INITIAL_ENV, policy.json.dumps({
        "tenant_id": str(TENANT), "project_id": str(PROJECT), "approved_user_id": str(USER), "source_sha256": SHA,
        "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
    }))
    with pytest.raises(N4OnlyPilotDenied):
        await _trigger(doc, general)
    monkeypatch.delenv(INITIAL_ENV)
    with pytest.raises(N4OnlyPilotDenied):
        await _trigger(doc, general)
    assert n4.calls == [] and general.calls == []


@pytest.mark.asyncio
async def test_retry_and_normal_paths_are_unchanged(monkeypatch, tasks):
    n4, general = tasks
    # NORMAL: no marker -> the general analysis task, never the N4-only worker.
    normal = _doc()
    assert (await _trigger(normal, general, generation=3))["task_name"] == "general"
    assert general.calls[0]["kwargs"]["generation"] == 3 and n4.calls == []
    # RETRY: legacy scope + legacy marker -> still the N4-only worker, verified by the RETRY verifier.
    import json
    rev = uuid4()
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "pilot")
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_ID", ENV)
    monkeypatch.setenv("C2PRO_N4_UAT_APPROVED_RAILWAY_ENVIRONMENT_ID", ENV)
    monkeypatch.setenv("C2PRO_N4_UAT_APPROVED_TENANT_ID", str(TENANT))
    doc_id = uuid4()
    monkeypatch.setenv("C2PRO_N4_ONLY_APPROVED_SCOPE", json.dumps({
        "tenant_id": str(TENANT), "project_id": str(PROJECT), "document_id": str(doc_id), "revision_id": str(rev),
        "source_sha256": N2_DIGEST, "approved_user_id": str(USER), "predecessor_generation": 2, "predecessor_fence": 8,
        "expected_windows": 23, "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
    }))
    retry_scope = N4OnlyPilotScope.from_environment()
    retry = _doc(pilot_marker(retry_scope))
    retry.id = doc_id
    assert (await _trigger(retry, general, generation=3))["task_name"] == "n4-only"
    assert len(n4.calls) == 1 and len(general.calls) == 1


@pytest.mark.asyncio
async def test_a_non_dict_marker_is_denied_with_no_task(scope, tasks):  # noqa: F811
    n4, general = tasks
    doc = _doc("INITIAL")
    with pytest.raises(N4OnlyPilotDenied):
        await _trigger(doc, general)
    assert n4.calls == [] and general.calls == []


# ------------------------------------------------------ one-shot exclusion ----
async def _post(h: Harness, content: bytes = PDF):
    return await _router().initial_upload_n4_only_pilot_endpoint(
        project_id=PROJECT, user_id=USER, tenant_id=TENANT, file=h.file(content), upload_use_case=h.use_case,
    )


def _markers(h: Harness) -> list[dict]:
    return [d.document_metadata["n4_only_pilot"] for d in h.docs.docs.values() if "n4_only_pilot" in d.document_metadata]


@pytest.mark.asyncio
async def test_second_sequential_post_is_rejected_as_consumed_and_writes_nothing(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)
    await _post(h)
    before = (len(h.docs.docs), len(h.revs.revisions), len(h.events.events), len(h.storage.puts), len(h.task.calls))
    with pytest.raises(HTTPException) as exc:
        await _post(h)
    assert exc.value.status_code == 409
    assert (len(h.docs.docs), len(h.revs.revisions), len(h.events.events), len(h.storage.puts), len(h.task.calls)) == before
    assert len(_markers(h)) == 1


@pytest.mark.asyncio
async def test_use_case_raises_the_specific_consumed_error(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)
    await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT, user_id=USER,
                             tenant_id=TENANT, n4_only_initial=scope)
    with pytest.raises(N4OnlyInitialAlreadyConsumed):
        await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT, user_id=USER,
                                 tenant_id=TENANT, n4_only_initial=scope)


@pytest.mark.asyncio
async def test_a_queue_crash_after_the_commit_still_consumes_the_scope(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch, broker_down=True)
    first = await _post(h)
    assert first.task_id is None and len(_markers(h)) == 1  # committed marker, nothing dispatched
    with pytest.raises(HTTPException) as exc:
        await _post(h)
    assert exc.value.status_code == 409 and h.task.calls == [] and len(_markers(h)) == 1


@pytest.mark.asyncio
async def test_a_commit_failure_does_not_consume_the_scope_and_the_retry_succeeds(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch, fail_commit_number=1)
    with pytest.raises(RuntimeError, match="TEST commit failure"):
        await _post(h)
    assert _markers(h) == []  # nothing marked -> not consumed
    h.docs.fail_commit_number = None
    h.docs.commits = 0
    response = await _post(h)
    assert response.task_id == "task-TEST-1" and len(_markers(h)) == 1


@pytest.mark.asyncio
async def test_concurrent_posts_in_one_process_create_exactly_one_intake(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)
    results = await asyncio.gather(_post(h), _post(h), _post(h), return_exceptions=True)
    ok = [r for r in results if not isinstance(r, BaseException)]
    denied = [r for r in results if isinstance(r, HTTPException)]
    assert len(ok) == 1 and len(denied) == 2 and {d.status_code for d in denied} == {409}
    assert len(_markers(h)) == 1 and len(h.revs.revisions) == 1 and len(h.task.calls) == 1


@pytest.mark.asyncio
async def test_an_expired_scope_is_denied_before_any_scan_or_write(monkeypatch):
    _env(monkeypatch, expires_at=(datetime.now(UTC) - timedelta(seconds=1)).isoformat())
    h = Harness(monkeypatch)
    scanned = []
    original = h.docs.list_for_project
    h.docs.list_for_project = lambda *a, **k: (scanned.append(1), original(*a, **k))[1]
    with pytest.raises(HTTPException) as exc:
        await _post(h)
    assert exc.value.status_code == 403 and scanned == [] and h.untouched()


@pytest.mark.asyncio
async def test_other_scopes_and_normal_uploads_do_not_consume_this_scope(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)
    # a normal upload of the very same PDF
    await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT, user_id=USER, tenant_id=TENANT)
    # an INITIAL document issued under a DIFFERENT approved scope (other digest)
    other = _doc(project_id=PROJECT)
    other.document_metadata["n4_only_pilot"] = {"scope_kind": "INITIAL", "scope_digest": "9" * 64}
    h.docs.docs[other.id] = other
    response = await _post(h)
    assert response.task_id == "task-TEST-1" and len(h.revs.revisions) == 2


# ------------------------------------------------------- exact readback ----
class Res:
    def __init__(self, rows=None, scalar=None):
        self.rows, self.scalar = rows or [], scalar

    def mappings(self):
        return self

    def one_or_none(self):
        assert len(self.rows) <= 1, "ambiguous: more than one row"
        return self.rows[0] if self.rows else None

    def all(self):
        return self.rows

    def scalar_one(self):
        return self.scalar


class Session:
    def __init__(self, run=None, findings=None, count=0):
        self.run, self.findings, self.count, self.statements = run, findings or [], count, []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.statements.append((sql, dict(params or {})))
        if "FROM public.n4_extraction_runs" in sql:
            return Res(rows=[self.run] if self.run else [])
        if "count(*)" in sql:
            return Res(scalar=self.count)
        if "n4_candidate_findings f" in sql:
            return Res(rows=self.findings)
        raise AssertionError(f"unexpected SQL: {sql[:60]}")


class ReadRepo:
    def __init__(self, doc, session):
        self.doc, self.session = doc, session

    async def get_by_id(self, tenant_id, document_id):
        return self.doc if tenant_id == self.doc.tenant_id and document_id == self.doc.id else None


FENCE = 3


def _pin(scope_, doc, rev, **over):
    pin = {
        "actor_id": str(USER), "scope_digest": scope_.digest, "tenant_id": str(TENANT), "project_id": str(PROJECT),
        "document_id": str(doc.id), "document_revision_id": str(rev), "generation": 1,
        "attempt_id": "55555555-5555-4555-8555-555555555555", "fencing_token": FENCE, "raw_pdf_sha256": SHA,
        "parsed_text_sha256": "11" * 32, "projection_sha256": N2_DIGEST, "total_windows": 7,
        "max_context_chars": 12000, "overlap_chars": 500, "window_plan_sha256": "22" * 32,
    }
    pin.update(over)
    return pin


def _read_doc(scope_, *, state="QUEUED", binding=True, parsed=True, projection=True, **marker_over):
    doc = _doc()
    rev = uuid4()
    marker = {**initial_marker(scope_, document_id=doc.id, revision_id=rev), "state": state}
    if binding:
        marker["n4_run"] = {"run_id": str(RUN_ID), "fencing_token": FENCE, "document_revision_id": str(rev)}
    if projection:  # the exact 16-field pin exists BEFORE any run, so it does not depend on the binding
        marker["n2_projection"] = _pin(scope_, doc, rev)
    marker.update(marker_over)
    doc.document_metadata["n4_only_pilot"] = marker
    if parsed:
        doc.document_metadata["parsed_text_revision_id"] = str(rev)
    return doc, rev


def _run_row(**over):
    row = {"run_id": RUN_ID, "status": "COMPLETE", "fencing_token": FENCE, "total_windows": 7, "source_sha256": N2_DIGEST}
    row.update(over)
    return row


FINDINGS = [{"finding_key": "F-1", "window_ordinal": 0, "claim": {"text": "synthetic"},
             "source_refs": [{"source_kind": "MODEL_SAFE_PROJECTION", "evidence_status": "EXACT_MODEL_SAFE_MATCH",
                              "analysis_span": [0, 3]}]}]


async def _get(doc, session, *, user=USER, tenant=TENANT, project=PROJECT):
    return await _router().read_n4_only_pilot_findings(
        project_id=project, document_id=doc.id, user_id=user, tenant_id=tenant, offset=0, limit=100,
        repo=ReadRepo(doc, session),
    )


@pytest.mark.asyncio
async def test_readback_returns_the_exact_bound_run_with_distinct_raw_sha_and_n2_digest(scope):  # noqa: F811
    doc, rev = _read_doc(scope)
    session = Session(run=_run_row(), findings=FINDINGS, count=1)
    out = await _get(doc, session)
    assert out["run_id"] == str(RUN_ID) and out["fencing_token"] == FENCE and out["generation"] == 1
    assert out["document_revision_id"] == str(rev)
    assert out["raw_source_sha256"] == SHA and out["n2_projection_sha256"] == N2_DIGEST != SHA
    assert out["n2_window_count"] == out["total_windows"] == 7 and "expected_windows" not in out  # never inherited
    assert out["n12_status"] == "UNASSESSED" and out["original_pdf_coverage"] == "UNVERIFIED" and out["trusted"] is False
    assert out["findings"][0]["review_state"] == "PROPOSED" and out["findings"][0]["pdf_quote_status"] == "UNVERIFIED"


@pytest.mark.asyncio
async def test_readback_query_is_exact_not_latest_and_has_no_predecessor_or_raw_sha_filter(scope):  # noqa: F811
    doc, rev = _read_doc(scope)
    session = Session(run=_run_row(), findings=FINDINGS, count=1)
    await _get(doc, session)
    sql, params = next((s, p) for s, p in session.statements if "n4_extraction_runs" in s)
    assert "ORDER BY" not in sql and "LIMIT" not in sql and "predecessor" not in sql
    assert "r.run_id = CAST(:run_id AS uuid)" in sql and "r.fencing_token = :fence" in sql
    assert "r.source_sha256 = :" not in sql  # the raw PDF SHA is NOT the N2 digest
    assert params == {"tenant": str(TENANT), "project": str(PROJECT), "document": str(doc.id), "revision": str(rev),
                      "run_id": str(RUN_ID), "fence": FENCE, "generation": 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("state,expected", [
    ("PARTIAL_UNASSESSED", "PARTIAL_UNASSESSED"), ("PROPOSED_N12_UNASSESSED", "COMPLETE"),
    ("NO_FINDINGS_UNASSESSED", "COMPLETE"), ("QUEUED", "COMPLETE"),
])
async def test_readback_preserves_partial_and_unassessed_states(scope, state, expected):  # noqa: F811
    doc, _ = _read_doc(scope, state=state)
    out = await _get(doc, Session(run=_run_row(), findings=FINDINGS, count=1))
    assert out["status"] == expected and out["pilot_status"] == state and out["n12_status"] == "UNASSESSED"


@pytest.mark.asyncio
async def test_without_a_g3_run_binding_queued_is_not_run_and_any_other_state_is_a_hold(scope):  # noqa: F811
    queued, _ = _read_doc(scope, binding=False, parsed=False)
    session = Session()
    out = await _get(queued, session)
    assert out["status"] == "NOT_RUN" and out["findings"] == [] and session.statements == []
    for state in ("PARTIAL_UNASSESSED", "PROPOSED_N12_UNASSESSED", "NO_FINDINGS_UNASSESSED"):
        doc, _ = _read_doc(scope, state=state, binding=False)
        session = Session(run=_run_row())  # a "latest" run exists, but it is NOT proof and is never looked up
        with pytest.raises(HTTPException) as exc:
            await _get(doc, session)
        assert exc.value.status_code == 409 and "HOLD" in str(exc.value.detail) and session.statements == []


@pytest.mark.asyncio
@pytest.mark.parametrize("binding", [
    {"run_id": "nope", "fencing_token": 3}, {"run_id": str(RUN_ID), "fencing_token": 0},
    {"run_id": str(RUN_ID), "fencing_token": True}, {"run_id": str(RUN_ID)}, "x", [],
    {"run_id": str(RUN_ID), "fencing_token": 3, "document_revision_id": str(uuid4())},
])
async def test_a_malformed_or_foreign_run_binding_is_refused_without_querying(scope, binding):  # noqa: F811
    doc, _ = _read_doc(scope)
    doc.document_metadata["n4_only_pilot"]["n4_run"] = binding
    session = Session(run=_run_row())
    with pytest.raises(HTTPException) as exc:
        await _get(doc, session)
    assert exc.value.status_code == 404 and session.statements == []


@pytest.mark.asyncio
async def test_a_bound_run_that_is_missing_or_superseded_is_404_never_not_run(scope):  # noqa: F811
    doc, _ = _read_doc(scope)
    with pytest.raises(HTTPException) as exc:
        await _get(doc, Session(run=None))
    assert exc.value.status_code == 404
    doc2, _ = _read_doc(scope)
    doc2.document_metadata["parsed_text_revision_id"] = str(uuid4())  # revision superseded
    with pytest.raises(HTTPException) as exc2:
        await _get(doc2, Session(run=_run_row()))
    assert exc2.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("who", [{"user": uuid4()}, {"tenant": uuid4()}, {"project": uuid4()}])
async def test_readback_denies_foreign_user_tenant_or_project_without_sql(scope, who):  # noqa: F811
    doc, _ = _read_doc(scope)
    session = Session(run=_run_row())
    with pytest.raises(HTTPException) as exc:
        await _get(doc, session, **who)
    assert exc.value.status_code == 404 and session.statements == []


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", [{"scope_digest": "0" * 64}, {"generation": 2}, {"source_sha256": "0" * 64},
                                      {"scope_kind": "RETRY"}, {"state": "DONE"}])
async def test_readback_denies_a_tampered_marker(scope, mutation):  # noqa: F811
    doc, _ = _read_doc(scope)
    doc.document_metadata["n4_only_pilot"].update(mutation)
    session = Session(run=_run_row())
    with pytest.raises(HTTPException) as exc:
        await _get(doc, session)
    assert exc.value.status_code == 404 and session.statements == []


@pytest.mark.asyncio
async def test_read_entitlement_survives_execution_expiry_but_not_revocation(monkeypatch, scope):  # noqa: F811
    doc, _ = _read_doc(scope)
    _env(monkeypatch, expires_at=(datetime.now(UTC) - timedelta(days=1)).isoformat())  # same identity, now expired
    # the digest binds expires_at, so a re-provisioned (different) expiry is a different scope -> denied
    with pytest.raises(HTTPException):
        await _get(doc, Session(run=_run_row()))
    live = N4OnlyInitialScope.from_environment_for_read()
    doc2, _ = _read_doc(live)  # marker issued under the expired-but-still-provisioned scope
    out = await _get(doc2, Session(run=_run_row(), findings=FINDINGS, count=1))
    assert out["run_id"] == str(RUN_ID)
    monkeypatch.delenv(INITIAL_ENV)  # revocation = removing the server-side policy
    with pytest.raises(HTTPException) as exc:
        await _get(doc2, Session(run=_run_row()))
    assert exc.value.status_code == 404


# ------------------------------------------------ addendum: durable claim + real hash ----
@pytest.mark.asyncio
async def test_without_an_accredited_durable_claim_owner_the_intake_is_an_explicit_hold_before_any_effect(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch, claim=None)
    scanned = []
    original = h.docs.list_for_project
    h.docs.list_for_project = lambda *a, **k: (scanned.append(1), original(*a, **k))[1]
    with pytest.raises(HTTPException) as exc:
        await _post(h)
    assert exc.value.status_code == 503 and "HOLD" in str(exc.value.detail)
    assert h.untouched() and scanned == []  # not even the local scan runs: the lock/scan are never the authority


@pytest.mark.asyncio
async def test_two_workers_sharing_the_claim_owner_cannot_both_intake_even_with_blind_local_state(monkeypatch, scope):  # noqa: F811
    owner = FakeClaimOwner()
    worker_a = Harness(monkeypatch, claim=owner)
    worker_b = Harness(monkeypatch, claim=owner)  # separate repos/locks: the local scan cannot see worker A
    await _post(worker_a)
    with pytest.raises(HTTPException) as exc:
        await _post(worker_b)
    assert exc.value.status_code == 409
    assert worker_b.untouched() and len(owner.consumed) == 1


@pytest.mark.asyncio
async def test_an_unavailable_claim_owner_is_a_hold_not_a_silent_pass(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)
    h.claim.boom = True
    with pytest.raises(HTTPException) as exc:
        await _post(h)
    assert exc.value.status_code == 503 and h.untouched()


@pytest.mark.asyncio
async def test_a_failed_commit_releases_the_claim_and_a_committed_intake_keeps_it(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch, fail_commit_number=1)
    with pytest.raises(RuntimeError, match="TEST commit failure"):
        await _post(h)
    assert h.claim.consumed == set() and h.claim.held == set()  # released, never spent without a marker
    h.docs.fail_commit_number, h.docs.commits = None, 0
    await _post(h)
    assert len(h.claim.consumed) == 1 and h.claim.held == set()


@pytest.mark.asyncio
async def test_the_real_file_hash_column_the_metadata_and_the_genesis_blob_hash_are_one_verified_value(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)
    response = await _post(h)
    document = h.docs.docs[response.id]
    revision = h.revs.revisions[0]
    assert document.file_hash == SHA == revision.blob_hash == document.document_metadata["file_hash"]
    assert document.document_metadata["n4_only_pilot"]["source_sha256"] == SHA


@pytest.mark.asyncio
async def test_the_normal_upload_keeps_its_existing_file_hash_behaviour(monkeypatch):
    monkeypatch.delenv(INITIAL_ENV, raising=False)
    h = Harness(monkeypatch)
    document = await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                                        user_id=USER, tenant_id=TENANT)
    assert document.file_hash is None and document.document_metadata == {"file_hash": SHA}  # unchanged (not widened)


@pytest.mark.asyncio
async def test_intake_then_trigger_end_to_end_binds_the_real_column(monkeypatch, scope, tasks):  # noqa: F811
    n4, general = tasks
    h = Harness(monkeypatch)
    response = await _post(h)
    document = h.docs.docs[response.id]
    document.upload_status = DocumentStatus.PARSED  # the worker parsed it (G3-owned step, simulated)
    result = await _trigger(document, general)
    assert result["task_name"] == "n4-only" and general.calls == [] and n4.calls[0]["kwargs"]["generation"] == 1
