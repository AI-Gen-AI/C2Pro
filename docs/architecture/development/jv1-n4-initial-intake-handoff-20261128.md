# JV1 N4-only INITIAL intake — delta + handoff to G3 / G1 / G5 (2026-11-28)

Base: `a008455ef284f32591869028e64f173db52d96ec` (frozen G1 tree untouched). Scope of this delta: router / upload / policy,
strictly INITIAL. It does **not** touch `ingestion_tasks.py`, `processing_authority.py`, the worker claim, `bridge/n4_only_pilot.py`,
the provider, the ledger, N12/N17, SQL/DDL, or any CI file.

## What is implemented (real owners, TEST IO only)
| Piece | File / symbol |
|---|---|
| INITIAL scope (server-provisioned, expiring, pinned UAT env): tenant, project, approved user, **exact PDF sha256**. Strict key set: no predecessor, no generation, no window count, no pre-issued document/revision id | `n4_only_pilot_policy.N4OnlyInitialScope` (env `C2PRO_N4_ONLY_INITIAL_SCOPE`) |
| INITIAL marker bound to identities issued by the upload owners | `initial_marker(scope, document_id, revision_id)` |
| Verifier for G3 to call | `require_marked_initial(marker, tenant_id, project_id, document_id, revision_id, generation)` |
| RETRY verifiers refuse an INITIAL marker (fail closed); RETRY marker shape unchanged (no `scope_kind`) | `require_marked_pilot`, `require_readable_pilot` |
| Upload: actor/tenant/project, contract+PDF, genesis owners present, **hash == approved** verified *before any write*; marker written in the **same commit** as genesis revision + event; **no snapshot enqueue** | `UploadDocumentUseCase.execute(..., n4_only_initial=scope)` |
| Endpoint: no client toggle; type forced to CONTRACT; commit first, then the ordinary ingestion task is enqueued once (the worker reads the committed marker); broker failure keeps the marker and reports manual recovery | `POST /projects/{project_id}/n4-only-pilot/initial-upload` |
| Normal upload / reprocess | unchanged (tests assert legacy order, snapshot, no marker, no env read) |

## Marker contract (INITIAL)
```json
{"scope_kind":"INITIAL","scope_digest":"<sha256 of INITIAL|tenant|project|user|source_sha|expires_at>",
 "document_id":"<uuid issued by upload>","revision_id":"<genesis revision uuid, rev_no=1>",
 "generation":1,"source_sha256":"<approved pdf sha>","state":"QUEUED"}
```
`generation = 1` is the genesis generation `processing_authority._ensure_row` assigns when a first ingestion finds no row
(there is **no predecessor and no fake error/gen0**). G3 may add its own keys (e.g. the effects-guard key); `require_marked_initial`
does not require an exact key set.

## STOP — physical dependencies owned by others (not edited here; the INITIAL task fails closed until they land)
1. **G3 `documents/application/n4_only_ingestion_effects_guard.py::_authorized_marker`** (and the worker claim in `core/tasks/ingestion_tasks.py`):
   today it calls `N4OnlyPilotScope.from_environment()` + `require_marked_pilot` and requires `grant.fencing_token > scope.predecessor_fence`
   and `metadata["parsed_text_revision_id"] == scope.revision_id` (true only for a retry). For `scope_kind == "INITIAL"` it must call
   `require_marked_initial(...)` and assert: stage INGESTION, `grant.generation == 1`, `grant.revision_id == marker.revision_id`,
   `grant.fencing_token >= 1`, and **not** require `parsed_text_revision_id` (not yet set on a first ingestion).
2. **Codex `analysis/application/n4_only_pilot.py:37-59`** (preflight): uses `require_marked_pilot`, `scope.predecessor_fence` and
   `scope.expected_windows`. For INITIAL the window count/N2 SHA must be **credited from the N2 projection after ingestion** (never pre-declared,
   never 23 invented); it needs an INITIAL branch.
3. **Recovery/read** (`documents/application/n4_only_enqueue_recovery.py`, `GET .../n4-only-pilot/findings`): RETRY-only today; they refuse an
   INITIAL marker (fail closed) until G3/G1 define INITIAL recovery/read.
4. Orphan note: like the normal upload, the document row commits before the revision; if the final commit fails there is an UPLOADED document
   with **no marker, no revision and no dispatch** (inert). Nothing is enqueued on any failure before the final commit.

## Not claimed
No real SolarMax data, no real authority, no DB/network, no end-to-end ingestion (blocked by 1–2). Tests prove the intake slice only.
