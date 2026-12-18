"""NEW focal tests: durable INITIAL claim (single transaction) and the authenticated exact GET.

Real: AdvisoryLockInitialClaim, UploadDocumentUseCase (INITIAL path), DI wiring, policy, router GET.
TEST IO only: a scripted SQL session, repositories, storage. No DB, network, subprocess, pip or secrets.
"""
from __future__ import annotations

from tests.unit.analysis import _offline_guard

_offline_guard.install()

from types import SimpleNamespace  # noqa: E402
from uuid import uuid4  # noqa: E402

import pytest  # noqa: E402

from src.analysis.application.n4_only_pilot_policy import (  # noqa: E402
    N4OnlyInitialHold,
    initial_marker,
)
from src.documents.application.n4_initial_claim import AdvisoryLockInitialClaim  # noqa: E402
from src.documents.domain.models import DocumentType  # noqa: E402
from tests.unit.analysis.test_n4_initial_intake import (  # noqa: E402
    PROJECT,
    SHA,
    TENANT,
    USER,
    Harness,
    scope,  # noqa: F401  (fixture re-export)
)
from tests.unit.analysis.test_n4_initial_trigger_readback import _router  # noqa: E402

# ------------------------------------------------------------------ claim ----


class ClaimSession:
    """Scripted SQL session: records statements, answers the three claim queries."""

    def __init__(self, *, guc=str(TENANT), spent=False):
        self.guc, self.spent, self.statements = guc, spent, []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.statements.append((sql, dict(params or {})))
        value = (
            self.guc if "current_setting" in sql
            else (1 if self.spent else None) if "FROM documents" in sql
            else None
        )
        return SimpleNamespace(scalar_one_or_none=lambda value=value: value)


@pytest.mark.asyncio
async def test_claim_authenticates_the_transaction_then_locks_then_checks_the_committed_marker(scope):  # noqa: F811
    session = ClaimSession()
    assert await AdvisoryLockInitialClaim(session).claim(
        tenant_id=TENANT, project_id=PROJECT, scope_digest=scope.digest) is True
    kinds = ["guc" if "current_setting" in s else "lock" if "pg_advisory_xact_lock" in s else "spent"
             for s, _ in session.statements]
    assert kinds == ["guc", "lock", "spent"]  # tenant context proven BEFORE locking; marker checked UNDER the lock
    lock_sql, lock_params = session.statements[1]
    assert "pg_advisory_xact_lock(hashtextextended(" in lock_sql  # same technique as the revision lineage lock
    assert lock_params == {"key": f"n4_only_initial_scope:{TENANT}:{PROJECT}:{scope.digest}"}
    spent_sql, spent_params = session.statements[2]
    assert spent_params == {"tenant": str(TENANT), "project": str(PROJECT), "kind": "INITIAL", "digest": scope.digest}
    assert "LIMIT 1" in spent_sql and "OFFSET" not in spent_sql and "ORDER BY" not in spent_sql  # exact predicate, no scan
    assert "revision.ingested" in spent_sql  # retained evidence in the SAME existing event (see the retention tests)


@pytest.mark.asyncio
async def test_claim_key_never_depends_on_a_document_id(scope):  # noqa: F811
    keys = []
    for _ in range(2):
        session = ClaimSession()
        await AdvisoryLockInitialClaim(session).claim(tenant_id=TENANT, project_id=PROJECT, scope_digest=scope.digest)
        keys.append(session.statements[1][1]["key"])
    assert keys[0] == keys[1] and "document" not in keys[0]  # two intakes with different new doc ids serialize on one key


@pytest.mark.asyncio
async def test_claim_is_false_when_a_committed_marker_exists(scope):  # noqa: F811
    assert await AdvisoryLockInitialClaim(ClaimSession(spent=True)).claim(
        tenant_id=TENANT, project_id=PROJECT, scope_digest=scope.digest) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("guc", [None, "", str(uuid4())])
async def test_claim_holds_without_the_request_transaction_tenant_context(scope, guc):  # noqa: F811
    session = ClaimSession(guc=guc)  # an intermediate commit would have dropped SET LOCAL -> None/''
    with pytest.raises(N4OnlyInitialHold):
        await AdvisoryLockInitialClaim(session).claim(tenant_id=TENANT, project_id=PROJECT, scope_digest=scope.digest)
    assert all("pg_advisory_xact_lock" not in s for s, _ in session.statements)  # never locks outside the tenant txn


# ------------------------------------------------- single-transaction intake ----
@pytest.mark.asyncio
async def test_initial_intake_is_one_transaction_claim_first_one_commit_complete_document(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)

    async def forbidden(*_a, **_k):
        raise AssertionError("select-then-update helpers silently skip an unflushed row and must not be used")

    for helper in ("update_metadata", "update_status", "update_storage_path"):
        setattr(h.docs, helper, forbidden)
    document = await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                                        user_id=USER, tenant_id=TENANT, n4_only_initial=scope)
    assert h.docs.commits == 1 and h.log == ["storage.put", "doc.add", "rev.append", "event.append", "commit"]
    assert h.claim.calls and h.claim.consumed  # claimed before the first effect, durable only because the commit succeeded
    assert document.upload_status.value == "uploaded" and document.storage_url
    assert document.file_hash == SHA == document.document_metadata["file_hash"]
    marker = document.document_metadata["n4_only_pilot"]
    assert marker == initial_marker(scope, document_id=document.id, revision_id=h.revs.revisions[0].revision_id)


@pytest.mark.asyncio
async def test_the_claim_precedes_every_effect_and_a_lost_claim_leaves_nothing(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)
    order = []
    original = h.claim.claim

    async def spy(**kw):
        order.append(("claim", list(h.log)))
        return await original(**kw)

    h.claim.claim = spy
    await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                             user_id=USER, tenant_id=TENANT, n4_only_initial=scope)
    assert order == [("claim", [])]  # no storage, row, revision or event existed when the claim ran
    loser = Harness(monkeypatch, claim=h.claim)  # another worker, same durable owner
    with pytest.raises(Exception) as exc:
        await loser.use_case.execute(project_id=PROJECT, file=loser.file(), document_type=DocumentType.CONTRACT,
                                     user_id=USER, tenant_id=TENANT, n4_only_initial=scope)
    assert exc.type.__name__ == "N4OnlyInitialAlreadyConsumed" and loser.untouched()


@pytest.mark.asyncio
async def test_a_storage_failure_after_the_claim_writes_no_row_and_releases_nothing_durable(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch)

    async def boom(content, key):
        raise RuntimeError("TEST storage down")

    h.storage.upload_bytes = boom
    with pytest.raises(RuntimeError, match="TEST storage down"):
        await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                                 user_id=USER, tenant_id=TENANT, n4_only_initial=scope)
    assert h.docs.docs == {} and h.revs.revisions == [] and h.events.events == [] and h.docs.commits == 0
    assert h.claim.consumed == set()  # the transaction was never committed: the claim lock dies with the rollback


@pytest.mark.asyncio
async def test_a_commit_failure_rolls_back_the_row_the_marker_and_the_claim_but_leaves_an_inert_blob(monkeypatch, scope):  # noqa: F811
    h = Harness(monkeypatch, fail_commit_number=1)
    with pytest.raises(RuntimeError, match="TEST commit failure"):
        await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                                 user_id=USER, tenant_id=TENANT, n4_only_initial=scope)
    assert h.docs.docs == {} and h.claim.consumed == set() and h.claim.held == set()
    assert len(h.storage.puts) == 1  # content-addressed orphan blob: inert, never referenced by any row


@pytest.mark.asyncio
async def test_the_normal_upload_path_is_the_original_multi_commit_flow(monkeypatch):
    h = Harness(monkeypatch, claim=None)
    document = await h.use_case.execute(project_id=PROJECT, file=h.file(), document_type=DocumentType.CONTRACT,
                                        user_id=USER, tenant_id=TENANT)
    assert h.docs.commits == 3 and document.file_hash is None and "n4_only_pilot" not in document.document_metadata
    assert len(h.snapshots) == 1


# ------------------------------------------------------------- DI wiring ----
def test_the_initial_wiring_binds_the_claim_to_the_shared_request_session():
    session = object()
    repo = SimpleNamespace(session=session)
    rev, event = SimpleNamespace(_session=session), SimpleNamespace(_session=session)
    use_case = _router().get_n4_initial_upload_use_case(repo=repo, storage=object(), project_repo=object(),
                                                        rev_repo=rev, event_repo=event)
    assert isinstance(use_case.initial_claim, AdvisoryLockInitialClaim) and use_case.initial_claim._session is session  # noqa: SLF001


def test_the_initial_wiring_refuses_to_run_when_the_writers_do_not_share_one_transaction():
    repo = SimpleNamespace(session=object())
    for rev, event in (
        (SimpleNamespace(_session=object()), SimpleNamespace(_session=repo.session)),
        (SimpleNamespace(_session=repo.session), SimpleNamespace(_session=object())),
    ):
        with pytest.raises(RuntimeError, match="shared transaction session"):
            _router().get_n4_initial_upload_use_case(repo=repo, storage=object(), project_repo=object(),
                                                     rev_repo=rev, event_repo=event)


def test_the_normal_wiring_has_no_claim_owner_and_cannot_reach_the_initial_path():
    repo = SimpleNamespace(session=object())
    use_case = _router().get_upload_use_case(repo=repo, storage=object(), project_repo=object(),
                                             rev_repo=object(), event_repo=object())
    assert use_case.initial_claim is None
