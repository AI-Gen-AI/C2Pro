"""Legitimate INITIAL N4-only intake (SolarMax-style first upload), under G3 authority / G1 integrator.

Real owners: scope policy, UploadDocumentUseCase (genesis revision), router endpoints.
Only external IO is TEST: repositories, object storage, Celery and the snapshot broker. No DB, network or secrets.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from src.analysis.application.n4_only_pilot_policy import (
    N4OnlyInitialScope,
    N4OnlyPilotDenied,
    N4OnlyPilotScope,
    initial_marker,
    pilot_marker,
    require_marked_initial,
    require_marked_pilot,
    require_readable_pilot,
)
from src.config import settings
from src.documents.application.upload_document_use_case import UploadDocumentUseCase
from src.documents.domain.models import DocumentStatus, DocumentType

TENANT = UUID("c30fe672-6654-4382-b7a4-e51cfc49c1b0")
PROJECT = UUID("9182c02b-0d3c-4568-835c-c4e76105a579")
USER = UUID("11111111-1111-4111-8111-111111111111")
ENV = "60aa9a4c-c231-4bd9-bc87-f76883ea7e0e"
PDF = b"%PDF-1.7 SYNTHETIC TEST BYTES ONLY - NOT A CONTRACT"
SHA = hashlib.sha256(PDF).hexdigest()
INITIAL_ENV = "C2PRO_N4_ONLY_INITIAL_SCOPE"


def _env(monkeypatch: pytest.MonkeyPatch, **override: object) -> dict[str, object]:
    details: dict[str, object] = {
        "tenant_id": str(TENANT), "project_id": str(PROJECT), "approved_user_id": str(USER),
        "source_sha256": SHA, "expires_at": (datetime.now(UTC) + timedelta(days=7)).isoformat(),
    }
    details.update(override)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", "pilot")
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_ID", ENV)
    monkeypatch.setenv("C2PRO_N4_UAT_APPROVED_RAILWAY_ENVIRONMENT_ID", ENV)
    monkeypatch.setenv("C2PRO_N4_UAT_APPROVED_TENANT_ID", str(TENANT))
    monkeypatch.setenv(INITIAL_ENV, json.dumps(details))
    return details


@pytest.fixture
def scope(monkeypatch: pytest.MonkeyPatch) -> N4OnlyInitialScope:
    _env(monkeypatch)
    return N4OnlyInitialScope.from_environment()


# ---------------------------------------------------------------- policy ----
def test_initial_scope_absent_fails_closed(monkeypatch):
    monkeypatch.delenv(INITIAL_ENV, raising=False)
    with pytest.raises(N4OnlyPilotDenied):
        N4OnlyInitialScope.from_environment()


@pytest.mark.parametrize("key,value", [
    ("RAILWAY_ENVIRONMENT_NAME", "production"), ("RAILWAY_ENVIRONMENT_ID", "wrong"),
    ("C2PRO_N4_UAT_APPROVED_TENANT_ID", "22222222-2222-4222-8222-222222222222"),
])
def test_initial_scope_requires_the_pinned_uat_environment(monkeypatch, scope, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(N4OnlyPilotDenied):
        N4OnlyInitialScope.from_environment()


@pytest.mark.parametrize("override", [
    {"expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat()},
    {"expires_at": "2099-01-01T00:00:00"},  # naive datetime
    {"source_sha256": "abc"}, {"source_sha256": SHA.upper()}, {"tenant_id": "not-a-uuid"},
    {"tenant_id": "22222222-2222-4222-8222-222222222222"},  # not the approved UAT tenant
])
def test_initial_scope_rejects_expired_or_malformed_values(monkeypatch, override):
    _env(monkeypatch, **override)
    with pytest.raises(N4OnlyPilotDenied):
        N4OnlyInitialScope.from_environment()


@pytest.mark.parametrize("extra", [
    {"predecessor_generation": 0}, {"predecessor_fence": 1}, {"expected_windows": 23},
    {"document_id": str(uuid4())}, {"revision_id": str(uuid4())}, {"generation": 0}, {"unknown": 1},
])
def test_initial_scope_never_accepts_predecessor_windows_or_pre_issued_identity(monkeypatch, extra):
    _env(monkeypatch, **extra)  # nothing is fabricated: a predecessor/gen0/N2 window count cannot be declared up front
    with pytest.raises(N4OnlyPilotDenied):
        N4OnlyInitialScope.from_environment()


def test_initial_scope_is_not_the_retry_scope(monkeypatch, scope):
    monkeypatch.delenv("C2PRO_N4_ONLY_APPROVED_SCOPE", raising=False)
    with pytest.raises(N4OnlyPilotDenied):
        N4OnlyPilotScope.from_environment()  # the retry scope stays absent; INITIAL does not enable RETRY
    assert not hasattr(scope, "predecessor_generation") and not hasattr(scope, "expected_windows")


def test_initial_marker_is_server_issued_distinct_from_retry_and_has_no_predecessor(scope):
    doc, rev = uuid4(), uuid4()
    marker = initial_marker(scope, document_id=doc, revision_id=rev)
    assert marker == {
        "scope_kind": "INITIAL", "scope_digest": scope.digest, "document_id": str(doc), "revision_id": str(rev),
        "generation": 1, "source_sha256": SHA, "state": "QUEUED",
    }
    assert not {"predecessor_generation", "predecessor_fence", "expected_windows"} & set(marker)


def test_digest_binds_every_scope_field(monkeypatch, scope):
    base = scope.digest
    for override in ({"project_id": str(uuid4())}, {"approved_user_id": str(uuid4())},
                     {"source_sha256": "0" * 64}, {"expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat()}):
        _env(monkeypatch, **override)
        assert N4OnlyInitialScope.from_environment().digest != base


def test_require_marked_initial_accepts_only_the_exact_issued_marker(scope):
    doc, rev = uuid4(), uuid4()
    marker = initial_marker(scope, document_id=doc, revision_id=rev)
    ok = {"tenant_id": TENANT, "project_id": PROJECT, "document_id": doc, "revision_id": rev, "generation": 1}
    assert require_marked_initial(marker, **ok) == scope
    bad_calls = [
        {**ok, "tenant_id": uuid4()}, {**ok, "project_id": uuid4()}, {**ok, "document_id": uuid4()},
        {**ok, "revision_id": uuid4()}, {**ok, "generation": 2}, {**ok, "generation": 0}, {**ok, "generation": True},
    ]
    for kwargs in bad_calls:
        with pytest.raises(N4OnlyPilotDenied):
            require_marked_initial(marker, **kwargs)
    for mutation in ({"scope_kind": "RETRY"}, {"scope_kind": None}, {"scope_digest": "0" * 64}, {"source_sha256": "0" * 64},
                     {"state": "DONE"}, {"generation": 2}, {"document_id": str(uuid4())}, {"revision_id": str(uuid4())}):
        with pytest.raises(N4OnlyPilotDenied):
            require_marked_initial({**marker, "scope_kind": "INITIAL", **mutation}, **ok)
    for not_a_marker in (None, [], "x", {}):
        with pytest.raises(N4OnlyPilotDenied):
            require_marked_initial(not_a_marker, **ok)


def test_retry_verifiers_refuse_an_initial_marker_and_legacy_markers_are_unchanged(monkeypatch, scope):
    doc, rev = uuid4(), uuid4()
    marker = initial_marker(scope, document_id=doc, revision_id=rev)
    for verify in (
        lambda: require_marked_pilot(marker, tenant_id=TENANT, project_id=PROJECT, document_id=doc, revision_id=rev, generation=1),
        lambda: require_readable_pilot(marker, tenant_id=TENANT, project_id=PROJECT, document_id=doc, revision_id=rev, generation=1, user_id=USER),
    ):
        with pytest.raises(N4OnlyPilotDenied, match="initial"):
            verify()
    retry = N4OnlyPilotScope(
        tenant_id=TENANT, project_id=PROJECT, document_id=doc, revision_id=rev, source_sha256=SHA,
        approved_user_id=USER, predecessor_generation=2, predecessor_fence=8, expected_windows=23,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    assert "scope_kind" not in pilot_marker(retry)  # RETRY marker shape is byte-for-byte what it was


# ------------------------------------------------------------ owner fakes ----
class Log(list):
    def __call__(self, event: str) -> None:
        self.append(event)


class FakeDocRepo:
    def __init__(self, log: Log, fail_commit_number: int | None = None) -> None:
        self.docs: dict[UUID, object] = {}
        self.log, self.commits, self.fail_commit_number = log, 0, fail_commit_number
        self._committed_meta: dict[UUID, dict] = {}
        self.on_commit = None
        self.on_rollback = None

    async def add(self, tenant_id, document):
        await asyncio.sleep(0)  # let a concurrent request interleave, as a real DB round-trip would
        self.docs[document.id] = document
        self.log("doc.add")

    async def list_for_project(self, tenant_id, project_id, skip, limit):
        await asyncio.sleep(0)
        rows = [d for d in self.docs.values() if d.project_id == project_id and d.tenant_id == tenant_id]
        return rows[skip: skip + limit], len(rows)

    async def commit(self):
        await asyncio.sleep(0)
        self.commits += 1
        self.log("commit")
        if self.fail_commit_number == self.commits:
            # a failed commit rolls the transaction back: uncommitted metadata changes disappear
            self.docs = {i: d for i, d in self.docs.items() if i in self._committed_meta}  # adds roll back
            for doc_id, meta in self._committed_meta.items():
                self.docs[doc_id].document_metadata = dict(meta)
            if self.on_rollback:
                self.on_rollback()
            raise RuntimeError("TEST commit failure")
        self._committed_meta = {i: dict(d.document_metadata) for i, d in self.docs.items()}
        if self.on_commit and any("n4_only_pilot" in d.document_metadata for d in self.docs.values()):
            self.on_commit()

    async def update_storage_path(self, tenant_id, document_id, key):
        self.docs[document_id].storage_url = key

    async def update_status(self, tenant_id, document_id, status, **_):
        self.docs[document_id].upload_status = status

    async def update_metadata(self, tenant_id, document_id, metadata):
        self.docs[document_id].document_metadata = dict(metadata)
        self.log("doc.metadata")

    async def refresh(self, entity):
        return None


class FakeClaimOwner:
    """TEST double for the G3/G2 durable atomic one-shot claim owner (shared between 'workers' to prove exclusion).

    A claim is held until the intake's marker commit makes it durable; a failed commit releases it (same-transaction
    semantics). This is a test port implementation, NOT evidence that such an owner exists in production.
    """

    def __init__(self) -> None:
        self.consumed: set[tuple] = set()
        self.held: set[tuple] = set()
        self.boom = False
        self.calls: list[tuple] = []

    async def claim(self, *, tenant_id, project_id, scope_digest):
        await asyncio.sleep(0)
        if self.boom:
            raise RuntimeError("TEST claim owner down")
        key = (tenant_id, project_id, scope_digest)
        self.calls.append(key)
        if key in self.consumed or key in self.held:
            return False
        self.held.add(key)
        return True

    def commit(self) -> None:
        self.consumed |= self.held
        self.held.clear()

    def rollback(self) -> None:
        self.held.clear()


class FakeRevisionRepo:
    def __init__(self, log: Log) -> None:
        self.revisions, self.log = [], log

    async def append_revision(self, revision):
        await asyncio.sleep(0)
        self.revisions.append(revision)
        self.log("rev.append")


class FakeEventRepo:
    def __init__(self, log: Log) -> None:
        self.events, self.log = [], log

    async def append(self, event):
        self.events.append(event)
        self.log("event.append")


class FakeStorage:
    def __init__(self, log: Log) -> None:
        self.puts, self.log = [], log

    async def file_exists(self, key):
        return False

    async def upload_bytes(self, content, key):
        self.puts.append(key)
        self.log("storage.put")


class FakeProjects:
    async def exists_by_id(self, project_id, tenant_id):
        return True


class FakeTask:
    def __init__(self, log: Log, repo: FakeDocRepo, boom: bool = False) -> None:
        self.calls, self.log, self.repo, self.boom = [], log, repo, boom

    def delay(self, **kwargs):
        if self.boom:
            raise RuntimeError("TEST broker down")
        doc = self.repo.docs[UUID(kwargs["document_id"])]
        self.calls.append({"kwargs": kwargs, "marker_at_dispatch": dict(doc.document_metadata).get("n4_only_pilot"),
                           "commits_at_dispatch": self.repo.commits})
        self.log("dispatch")
        return SimpleNamespace(id="task-TEST-1")


class Harness:
    def __init__(self, monkeypatch, *, fail_commit_number=None, with_revisions=True, broker_down=False,
                 claim="default"):
        self.log = Log()
        self.docs = FakeDocRepo(self.log, fail_commit_number)
        self.revs = FakeRevisionRepo(self.log) if with_revisions else None
        self.events = FakeEventRepo(self.log) if with_revisions else None
        self.storage = FakeStorage(self.log)
        self.task = FakeTask(self.log, self.docs, boom=broker_down)
        self.snapshots: list[dict] = []
        monkeypatch.setattr(settings, "allowed_document_types", [".pdf"])
        monkeypatch.setattr(settings, "max_upload_size_mb", 5)
        monkeypatch.setattr("src.core.tasks.ingestion_tasks.process_document_async", self.task)
        monkeypatch.setattr(
            "src.documents.application.upload_document_use_case.enqueue_project_snapshot",
            lambda **kw: (self.snapshots.append(kw), self.log("snapshot.enqueue")),
        )
        self.claim = FakeClaimOwner() if claim == "default" else claim
        if self.claim is not None:
            self.docs.on_commit, self.docs.on_rollback = self.claim.commit, self.claim.rollback
        self.use_case = UploadDocumentUseCase(
            self.docs, self.storage, FakeProjects(), self.revs, self.events, initial_claim=self.claim,
        )

    @staticmethod
    def file(content: bytes = PDF, name: str = "TEST-synthetic.pdf"):
        buf = BytesIO(content)

        async def read():
            return buf.read()

        return SimpleNamespace(filename=name, size=len(content), file=buf, read=read)

    def untouched(self) -> bool:
        return not self.log and not self.docs.docs and not self.storage.puts and not self.snapshots and not self.task.calls


def _args(h: Harness, **over):
    base = {"project_id": PROJECT, "file": h.file(), "document_type": DocumentType.CONTRACT, "user_id": USER, "tenant_id": TENANT}
    base.update(over)
    return base


# ------------------------------------------------------------- use case ----
@pytest.mark.asyncio
async def test_initial_upload_commits_genesis_and_marker_together_and_enqueues_no_snapshot(monkeypatch, scope):
    h = Harness(monkeypatch)
    document = await h.use_case.execute(**_args(h), n4_only_initial=scope)
    revision = h.revs.revisions[0]
    assert revision.rev_no == 1 and revision.parent_revision_id is None and revision.blob_hash == SHA
    assert h.use_case.created_revision_id == revision.revision_id
    assert document.document_metadata["n4_only_pilot"] == initial_marker(scope, document_id=document.id, revision_id=revision.revision_id)
    assert document.document_metadata["file_hash"] == SHA
    # single transaction: the COMPLETE document (marker included) is added once, then genesis + event, then ONE commit
    assert h.log[-4:] == ["doc.add", "rev.append", "event.append", "commit"], h.log
    assert h.docs.commits == 1 and "doc.metadata" not in h.log  # no select-then-update helper, no intermediate commit
    assert h.snapshots == [] and "snapshot.enqueue" not in h.log
    assert h.task.calls == []  # the use case itself never dispatches


@pytest.mark.asyncio
async def test_wrong_pdf_hash_is_denied_before_any_write(monkeypatch, scope):
    h = Harness(monkeypatch)
    with pytest.raises(N4OnlyPilotDenied):
        await h.use_case.execute(**_args(h, file=h.file(PDF + b" tampered")), n4_only_initial=scope)
    assert h.untouched() and h.revs.revisions == [] and h.events.events == []


@pytest.mark.asyncio
@pytest.mark.parametrize("over", [
    {"tenant_id": uuid4()}, {"project_id": uuid4()}, {"user_id": uuid4()},
    {"document_type": DocumentType.BUDGET}, {"file": Harness.file(PDF, "TEST-synthetic.docx")},
])
async def test_wrong_identity_type_or_format_is_denied_before_any_write(monkeypatch, scope, over):
    h = Harness(monkeypatch)
    with pytest.raises((N4OnlyPilotDenied, HTTPException)):
        await h.use_case.execute(**_args(h, **over), n4_only_initial=scope)
    assert h.untouched()


@pytest.mark.asyncio
async def test_initial_upload_without_the_genesis_owners_is_denied(monkeypatch, scope):
    h = Harness(monkeypatch, with_revisions=False)
    with pytest.raises(N4OnlyPilotDenied):
        await h.use_case.execute(**_args(h), n4_only_initial=scope)
    assert h.untouched()


@pytest.mark.asyncio
async def test_commit_failure_never_leaves_a_marker_or_snapshot_or_dispatch(monkeypatch, scope):
    h = Harness(monkeypatch, fail_commit_number=1)  # the one and only (final) commit
    with pytest.raises(RuntimeError, match="TEST commit failure"):
        await h.use_case.execute(**_args(h), n4_only_initial=scope)
    assert h.snapshots == [] and h.task.calls == []
    assert h.log[-1] == "commit" and h.docs.commits == 1


@pytest.mark.asyncio
async def test_legacy_upload_is_unchanged_without_authorization(monkeypatch):
    monkeypatch.delenv(INITIAL_ENV, raising=False)  # nothing about the initial scope is consulted
    h = Harness(monkeypatch)
    document = await h.use_case.execute(**_args(h))
    assert "n4_only_pilot" not in document.document_metadata and document.document_metadata == {"file_hash": SHA}
    assert len(h.snapshots) == 1 and h.snapshots[0]["tenant_id"] == TENANT
    assert h.log[-4:] == ["rev.append", "event.append", "commit", "snapshot.enqueue"], h.log  # legacy order intact
    assert document.upload_status == DocumentStatus.UPLOADED


# --------------------------------------------------------------- router ----
def _router():
    from src.documents.adapters.http import router as r
    return r


@pytest.mark.asyncio
async def test_initial_endpoint_is_denied_before_any_io_when_the_scope_is_absent(monkeypatch):
    monkeypatch.delenv(INITIAL_ENV, raising=False)

    class Never:
        def __getattribute__(self, name):
            raise AssertionError("forbidden touch before authorization")

    with pytest.raises(HTTPException) as exc:
        await _router().initial_upload_n4_only_pilot_endpoint(
            project_id=PROJECT, user_id=USER, tenant_id=TENANT, file=Never(), upload_use_case=Never(),
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("over", [{"user_id": uuid4()}, {"tenant_id": uuid4()}, {"project_id": uuid4()}])
async def test_initial_endpoint_denies_wrong_actor_before_reading_the_file(monkeypatch, scope, over):
    class Never:
        def __getattribute__(self, name):
            raise AssertionError("forbidden touch before authorization")

    kwargs = {"project_id": PROJECT, "user_id": USER, "tenant_id": TENANT, "file": Never(), "upload_use_case": Never()}
    kwargs.update(over)
    with pytest.raises(HTTPException) as exc:
        await _router().initial_upload_n4_only_pilot_endpoint(**kwargs)
    assert exc.value.status_code == 403


async def _call_initial(h: Harness, content: bytes = PDF):
    return await _router().initial_upload_n4_only_pilot_endpoint(
        project_id=PROJECT, user_id=USER, tenant_id=TENANT, file=h.file(content), upload_use_case=h.use_case,
    )


@pytest.mark.asyncio
async def test_initial_endpoint_dispatches_exactly_one_n4_only_task_after_the_commit(monkeypatch, scope):
    h = Harness(monkeypatch)
    response = await _call_initial(h)
    revision = h.revs.revisions[0]
    assert len(h.task.calls) == 1
    call = h.task.calls[0]
    assert call["kwargs"] == {"document_id": str(response.id), "revision_id": str(revision.revision_id)}  # no client toggle, no generation override
    assert call["marker_at_dispatch"] == initial_marker(scope, document_id=response.id, revision_id=revision.revision_id)
    assert call["commits_at_dispatch"] == h.docs.commits == 1 and h.log[-1] == "dispatch"
    assert h.snapshots == [] and response.task_id == "task-TEST-1"
    assert response.document_type == DocumentType.CONTRACT  # the type is server-fixed, never taken from the client


@pytest.mark.asyncio
async def test_initial_endpoint_wrong_pdf_is_403_with_no_effects(monkeypatch, scope):
    h = Harness(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        await _call_initial(h, PDF + b"x")
    assert exc.value.status_code == 403 and h.untouched()


@pytest.mark.asyncio
async def test_initial_endpoint_commit_failure_never_dispatches(monkeypatch, scope):
    h = Harness(monkeypatch, fail_commit_number=1)
    with pytest.raises(RuntimeError, match="TEST commit failure"):
        await _call_initial(h)
    assert h.task.calls == [] and h.snapshots == [] and "dispatch" not in h.log


@pytest.mark.asyncio
async def test_initial_endpoint_broker_failure_keeps_the_committed_marker_and_flags_manual_recovery(monkeypatch, scope):
    h = Harness(monkeypatch, broker_down=True)
    response = await _call_initial(h)
    assert response.task_id is None and "manual" in response.status_detail.lower()
    assert h.docs.docs[response.id].document_metadata["n4_only_pilot"]["scope_kind"] == "INITIAL"
    assert h.snapshots == [] and h.task.calls == []  # no silent second path / fallback dispatch


@pytest.mark.asyncio
async def test_normal_upload_endpoint_is_unchanged_and_never_reads_the_initial_scope(monkeypatch):
    monkeypatch.delenv(INITIAL_ENV, raising=False)
    h = Harness(monkeypatch)
    response = await _router().upload_document_for_processing(
        project_id=PROJECT, user_id=USER, tenant_id=TENANT, document_type=DocumentType.CONTRACT,
        file=h.file(), upload_use_case=h.use_case,
    )
    assert len(h.task.calls) == 1 and h.task.calls[0]["marker_at_dispatch"] is None
    assert h.task.calls[0]["kwargs"]["revision_id"] == str(h.revs.revisions[0].revision_id)
    assert len(h.snapshots) == 1 and response.task_id == "task-TEST-1"
