# JV1 N4-only INITIAL — exact 16-field pin GET + retained-consumption evaluation (successor of 23a0d079)

Supersedes the five-field `n2_projection` credit of `jv1-n4-initial-claim-exact-get-handoff-20261128.md` (section A) — nothing else.

Touched: router (GET) / policy / upload use case / claim owner / the existing `revision.ingested` factory / tests. Untouched: G3/G2 files, runner/store/provider/ledger, repositories,
migrations, CI, DB. **Nothing below certifies PostgreSQL behaviour**: evidence classes are CODE-TESTED (offline focal), SOURCE-READ (migration/ORM text, not proof) and NOT-CERTIFIED.

## 1. GET — G3 contract #7246709651 (CODE-TESTED)
`marker["n2_projection"]` carries EXACTLY 16 fields (`actor_id, scope_digest, tenant_id, project_id, document_id, document_revision_id, generation, attempt_id, fencing_token,
raw_pdf_sha256, parsed_text_sha256, projection_sha256, total_windows, max_context_chars, overlap_chars, window_plan_sha256`), written BEFORE any run/reservation, immutable. Neither my earlier
five fields nor an anticipated run are accepted (17th field / old shape => denied). Authentication = exact equality with the server scope (actor, scope_digest, raw PDF SHA), the request
identities (tenant/project/document) and the marker revision; generation 1; digests are valid hex and never equal to the raw PDF SHA; numeric ranges; when `n4_run` exists its fence must equal the pin's.
States: pin or nothing without a run + `QUEUED` => `NOT_RUN`, `terminal:false`, no ledger query; any later state without a run => `409 HOLD`; a run without a pin => `409 HOLD` (run not queried);
foreign/malformed pin => `404` before SQL; run found by exact `run_id`+fence+revision+generation (no ORDER BY/latest) and `run.source_sha256 == pin.projection_sha256`, `run.total_windows == pin.total_windows`,
`run.fencing_token == pin.fencing_token`, else `409 CONTRADICTION` (never COMPLETED, no findings read). `PARTIAL_UNASSESSED` / N12 `UNASSESSED` preserved.

## 2. Retained exact `scope_digest` — implemented minimum, physical certification HOLD
Implementation (CODE-TESTED): the SAME existing `revision.ingested` event, appended by the same event owner in the same single transaction and under the same advisory lock, now carries
`payload["n4_only_initial"] = {"scope_digest": <digest>}` (additive; normal and re-upload payloads are byte-for-byte unchanged; no separate event, table, ledger or tombstone). The claim's one exact statement
treats the scope as spent if EITHER the committed document marker OR that retained event exists (tenant+project+event_type+digest; `LIMIT 1`, no scan).

Verification of the requested items:
* **Transaction continuity (CODE-TESTED + SOURCE-READ):** one commit; tenant GUC proven before locking; the lock/marker/event/row commit or roll back together. SOURCE-READ: `get_session` installs `SET LOCAL` once.
* **Tenant context after commit/refresh/enqueue (CODE-TESTED):** the INITIAL path now performs NO DB access after the commit (the previous `refresh()` would run in a new transaction without the tenant GUC and, under a
  non-owner RLS role, silently return nothing). The document is complete in memory (timestamps included); enqueue is a broker call only. A test makes any post-commit repository call fail.
* **Rollback/replay (CODE-TESTED with test doubles):** failure before the commit leaves no row, marker, event or claim (inert content-addressed blob only); replay after rollback succeeds; replay after commit is `409` (also after a queue crash).
* **Removal/substitution (SOURCE-READ, NOT certified):** `project_events` has `trg_project_events_immutable` (a BEFORE UPDATE-or-DELETE row trigger that raises 'project_events is append-only', unconditional, never redefined);
  `source_revision_id` is `ON DELETE SET NULL`, which is itself an UPDATE of the event row, so by source a revision/document removal while its `revision.ingested` event exists would hit the trigger and be refused (this also means
  such documents cannot currently be hard-removed — a product consequence for G1). The event therefore outlives the document row in any path that bypasses that FK (a test double proves the claim stays spent when the row is gone).
  Substitution: an event cannot be rewritten; a forged INSERT with a matching digest can only SPEND the scope (fail closed).
* **All incoming references (SOURCE-READ):** into `project_events`: `project_snapshots.source_event_id` (SET NULL); no other FK. Into `document_revisions`: `project_events.source_revision_id` (SET NULL). `project_id`/`tenant_id` on events have no FK, so a project removal does not cascade.
* **ACL (SOURCE-READ, NOT certified):** RLS enabled with tenant-context policies; the migrations read here add no privilege revocation for `project_events`, so the append-only trigger is the only mutation guard. A privileged bypass
  (owner/superuser disabling the trigger, `session_replication_role=replica`, emptying or dropping the table) is NOT blocked by a row trigger. The effective role/ACL/RLS (FORCE, BYPASSRLS) on the target database is unknown to this delta.

Decision for G1/G3/G5: keep `AdvisoryLockInitialClaim` wired as the ratified LOCAL candidate; physical certification of lock + retained event + ACL stays HOLD until a PG LV by the owners. If they reject the owner, dropping `initial_claim`
from `get_n4_initial_upload_use_case` restores `503 HOLD` before any effect (tested).
