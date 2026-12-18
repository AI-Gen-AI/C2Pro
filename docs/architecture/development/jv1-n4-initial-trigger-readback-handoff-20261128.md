# JV1 N4-only INITIAL — trigger, exact readback, one-shot claim, real file hash (successor of 11e440b6)

Paths touched: router / upload / trigger / policy / tests only. NOT touched: `ingestion_tasks.py`, `processing_authority.py`, the effects guard,
enqueue recovery, `n4_only_pilot.py`, runner/store/provider/ledger, CI, DB/DDL.

## 1. Trigger (INITIAL, no longer retry-only)
`TriggerDocumentAnalysisUseCase.execute` dispatches by `marker.scope_kind`:
`INITIAL` -> `require_marked_initial(marker, tenant, project, document, revision, generation, actor_id=Document.created_by,
raw_sha256=Document.file_hash)`; generation must be exactly 1; the REAL `Document.file_hash` column must equal both the approved raw PDF
SHA and `metadata.file_hash`. Only `process_document_n4_only_pilot_async` is ever called; any denial raises (no general/snapshot fallback,
no invented error/predecessor). RETRY and normal paths are unchanged.

## 2. Real `Document.file_hash` (LV #1285/7239886303, 7239889147)
Root cause: the creation owner built `Document(...)` without the hash it had already computed, so the column stayed NULL while
`metadata.file_hash` and `revision.blob_hash` were right; G3's guard (5959f717) correctly refused. Fix at the creation owner
(`UploadDocumentUseCase`, INITIAL only): the column is set from the hash **verified from the uploaded bytes** (never copied from metadata),
and an invariant requires `Document.file_hash == genesis.blob_hash == metadata.file_hash == approved raw SHA` before the revision is appended.
The repository already persisted/mapped the column (no second writer, no guard relaxed). The normal upload is intentionally unchanged
(its column stays NULL as before; widening it would change re-upload dedupe semantics — a G1/G3 decision).

## 3. One-shot claim — explicit HOLD (no durable owner is accredited)
No unique constraint, lock or lookup exists in the repository for "scope consumed". The intake therefore requires an injected
`InitialClaimOwner` (`policy.InitialClaimOwner.claim(tenant_id, project_id, scope_digest) -> bool`, True for exactly ONE caller across all
workers, committing/rolling back with the intake's final commit). **It is not wired in `get_upload_use_case`**, so in the real runtime the INITIAL
endpoint answers `503 HOLD` BEFORE any scan, storage, row, revision, event, marker or dispatch. The process-local `asyncio.Lock` and the bounded
`list_for_project` scan remain only as focal controls; they are **not** a multi-worker guarantee and are never reported as one-shot authority.
Needed from G3/G2: an atomic durable claim source (e.g. an existing owner's lock/unique mechanism), without a new ledger/DB owned by this delta.

## 4. Exact readback (GET `.../n4-only-pilot/findings`, INITIAL branch)
Entitlement: current server scope (`from_environment_for_read`; survives execution expiry, revoked by removing the policy), approved user, tenant, project.
Run: only the binding the worker owner records in the marker — `marker["n4_run"] = {"run_id": <uuid>, "fencing_token": <int>=1+[, "document_revision_id"]}` —
queried by exact `run_id` + `fencing_token` + revision + generation 1 joined to the processing operation; **no `ORDER BY`/latest, no predecessor, no raw-SHA filter**.
Without a binding: `QUEUED` -> `NOT_RUN`; any later state -> `409 HOLD` (the run is never inferred). Response keeps `raw_source_sha256` (approved PDF) separate from
`n2_projection_sha256` / `n2_window_count` (credited by the run); no expected window count (no 23) is inherited. `PARTIAL_UNASSESSED` and N12 `UNASSESSED` are preserved.
Dependency for G3: write `marker["n4_run"]` when the N4 run is created (run_id + fence), and `parsed_text_revision_id` after parse.

## 5. Offline evidence
`-p _offline_guard -p no:benchmark` blocks socket/DNS, subprocess/Popen, os.system/popen/exec/fork, asyncio subprocess, urllib and thus pip/spaCy
auto-download from interpreter start (pytest-benchmark's startup `git` call is disabled explicitly). The 50 failures + 3 errors recorded earlier are
unchanged, unresolved, and preserved as evidence (not part of this delta).
