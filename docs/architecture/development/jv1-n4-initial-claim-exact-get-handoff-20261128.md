# JV1 N4-only INITIAL — L0-001-INITIAL-CLAIM decision + authenticated exact GET (successor of 4fa1d99e)

Touched: router / upload / new `documents/application/n4_initial_claim.py` / policy / tests. Untouched: `ingestion_tasks.py`, `processing_authority.py`, guard, enqueue
recovery, `n4_only_pilot.py`, runner/store/provider/ledger, repositories, CI, DB/DDL. Baseline `a008455e` intact. FINANCIAL_NO_GO / CODE_GO HOLD unchanged.

## A. Exact GET (done)
`marker["n2_projection"] = {"sha256","window_count","run_id","fencing_token","document_revision_id"}` (strict keys) is authenticated by exact cross-binding to the nested
`marker["n4_run"]` (`run_id`,`fencing_token`,`document_revision_id`), the marker revision and the approved actor/tenant/project (`require_readable_initial`). The N2 digest must differ
from the raw PDF SHA; `window_count` is 1..64 and is never inherited from the scope. The run is read by exact `run_id`+`fence`+revision+generation 1 (no `ORDER BY`, no latest) and
`run.source_sha256` / `run.total_windows` must equal the credit. Any disagreement => `409 CONTRADICTION` (never `COMPLETED`, no findings read). Binding without credit => `409 HOLD`
(run not queried). Credit without binding, or foreign/malformed credit => `404` before any SQL. G3 writes `n4_run` + `n2_projection` when the run is created/credited.

## B. L0-001-INITIAL-CLAIM — mechanism located and implemented (needs PG verification)
Facts established from source:
1. `get_session` installs `SET LOCAL app.current_tenant` once; every `commit()` discards it. The legacy upload commits twice before the genesis commit, so a transaction-scoped lock/GUC cannot
   span it. => INITIAL got its own path with exactly ONE commit.
2. `add()` does not flush and `update_storage_path/status/metadata` are `select` + `if orm_document:` (autoflush off): on an unflushed row they silently do nothing (they would drop the marker).
   => the complete `Document` (status, storage_url, raw `file_hash`, metadata incl. marker) is built before the single `add`; no update helper is used (a test makes them raise).
3. Existing durable mechanisms reused (no new table/ledger/scan/local lock): `pg_advisory_xact_lock(hashtextextended(key,0))` (same technique as `lock_lineage`) keyed by
   `(tenant, project, scope_digest)` — independent of the not-yet-issued document ids; and the committed marker in `documents.document_metadata` (JSONB) as consumption proof via an exact predicate
   (`LIMIT 1`, no pagination).
4. `AdvisoryLockInitialClaim.claim` first requires `current_setting('app.current_tenant') == tenant` (proves it is still the request transaction that began with `SET LOCAL`; any intermediate commit
   would have dropped it and the lock), then locks, then checks the marker. Order in the intake: validate -> actor -> PDF/owners -> exact raw hash -> **claim** -> storage -> row+genesis+event -> **one commit**
   -> (router) dispatch. Rollback/commit failure releases the lock and rolls back row, marker and claim; the content-addressed blob is an inert orphan. Post-commit queue crash keeps the marker (scope spent).
5. DI: `get_n4_initial_upload_use_case` binds the claim to `repo.session` and refuses to wire (500, fail closed) unless the revision and event writers share that exact session.
   The normal `get_upload_use_case` has no claim owner and the normal upload is the original multi-commit flow (test asserts 3 commits, NULL column, snapshot enqueued).
Not available to verify here (no DB): behaviour on a real PostgreSQL 16. Required LV on PG16 (non-owner role, RLS on): (a) two concurrent POSTs of the same scope => exactly one marker, the other 409 after the winner commits;
(b) the loser's predicate sees the committed marker under READ COMMITTED; (c) `current_setting` equals the tenant inside the endpoint's transaction; (d) rollback releases the lock; (e) the three writers share one session.
Decisions still needed (exact): **G3/G2** accept `AdvisoryLockInitialClaim` as the one-shot claim owner (or name another); **G1/G3** decide the tombstone question: hard-deleting the consumed document removes the only
consumption record (a durable tombstone would require a new store, which was ruled out) — until decided, deleting a consumed INITIAL document re-opens its scope.
If G3/G2 reject the owner, revert only `get_n4_initial_upload_use_case` to omit `initial_claim`: the use case then answers `503 HOLD` before any effect (tested).
