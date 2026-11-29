# ADR-018 amendment proposal: Journey v1 project Score

**Status:** PROPOSED — pending product approval and L0 integration; does not supersede the accepted ADR-018.
**Date:** 2026-11-29
**Source:** docs/architecture/development/c2pro-journey-v1-replan-20261129.md (v3, R7/R8).
**Scope:** A17, A26 phase 2 + A18; consumer contract for G4/A22.

## Decision proposed

The Score describes project state, not the quality of an extraction or the fraction of findings clicked.
Exposure and relational Coherence are distinct: coherent documents can describe a critically
exposed project. Do not silently substitute one for the other or change the legacy Score contract.

- Validated: exposure from evidence-backed findings whose effective human decisions have
  been finalized against the current approved source revision. A per-finding click alone is
  not a final project approval. An approved revision is not proof of mitigation.
- Projected: exposure if pending evidence-backed findings and their proposed classifications
  were incorporated, in addition to the validated set. Do not count the same finding twice.
- Confirmed means a human accepted the finding; mitigated means a demonstrated change in the
  project state supported by evidence. Confirmation cannot improve exposure by itself.
- Missing evidence is UNKNOWN, not zero, not 100 and not a clean finding count. If open
  required coverage gaps remain, the validated headline is PENDING even if some findings
  are already confirmed. Preserve supported dimensional observations.
- Use the existing six dimensions and canonical severities. No new taxonomy or score weights
  are approved by this amendment. Numeric exposure scores remain withheld until its methodology
  and calibration are approved; synthetic test values are not production calibration.
- Keep source evidence immutable. Effective severity/dimension corrections are read from the
  existing HITL decision event and its typed classification metadata (R7), not evidence_refs.
  Do not treat rejected, stale or superseded decisions as current.

## Consumer contract proposed for G4 (A22)

Additive optional dashboard member, enabled only when C2PRO_SCORE_EXPOSURE=1.
When the flag is off, omit exposure and preserve the legacy Score fields; A17's independent evaluation_is_stale remains additive.
When on, the exposure member always exists; an unavailable number is JSON null.

| Field | Type | Meaning |
| --- | --- | --- |
| exposure.validated | number [0,100] or null | Approved-revision exposure, higher means less assessed exposure (existing A26 orientation) |
| exposure.projected | number [0,100] or null | Score including eligible pending findings; cannot exceed validated when both exist |
| exposure.sub_scores | array of exactly six objects | Stable order SCOPE, BUDGET, TIME, TECHNICAL, LEGAL, QUALITY |
| sub_scores[].dimension | enum of six dimensions | Stable UI key |
| sub_scores[].validated | number [0,100] or null | Validated dimensional exposure |
| sub_scores[].projected | number [0,100] or null | Projected dimensional exposure |
| sub_scores[].pending_reason | string or null | Dimension-specific reason; null only when no withholding reason applies |
| exposure.pending_reason | string or null | Headline withholding reason |
| evaluation_is_stale | boolean | Persisted evaluation does not cover the current approved revision |

Reason codes proposed: PENDING_APPROVAL, COVERAGE_GAPS, INSUFFICIENT_EVIDENCE,
EVALUATION_PENDING, CALIBRATION_PENDING. UNKNOWN is the UI state for insufficient evidence;
PENDING is the UI state for approval, coverage gaps, stale evaluation or calibration.
Use a neutral/unknown fallback for an unrecognized reason; never manufacture a number.
A reason explains withholding and may coexist with a numeric projected value.
A stale approved-revision evaluation cannot be displayed as current validated exposure.

Example, flag on and coverage incomplete (illustrative, not computed):

```json
{
  "evaluation_is_stale": true,
  "exposure": {
    "validated": null,
    "projected": null,
    "sub_scores": [
      {"dimension":"SCOPE","validated":null,"projected":null,"pending_reason":"COVERAGE_GAPS"},
      {"dimension":"BUDGET","validated":null,"projected":null,"pending_reason":"INSUFFICIENT_EVIDENCE"},
      {"dimension":"TIME","validated":null,"projected":null,"pending_reason":"EVALUATION_PENDING"},
      {"dimension":"TECHNICAL","validated":null,"projected":null,"pending_reason":"INSUFFICIENT_EVIDENCE"},
      {"dimension":"LEGAL","validated":null,"projected":null,"pending_reason":"COVERAGE_GAPS"},
      {"dimension":"QUALITY","validated":null,"projected":null,"pending_reason":"INSUFFICIENT_EVIDENCE"}
    ],
    "pending_reason":"COVERAGE_GAPS"
  }
}
```

## G4/A22 implementation handoff (2026-11-29, proposal)

Endpoint: `GET /api/v1/coherence/dashboard/{project_id}`, consumed through the existing
web query/proxy. `exposure` is optional on the wire, but its four members are required
when present. `evaluation_is_stale` is the separate A17 top-level boolean, not inside
`exposure`. During rollout it may be absent on the older backend: absence is not evidence
of freshness. No new endpoint or consumer-side score formula.

UI contract (Spanish labels illustrative; existing i18n applies):

| Server state | Validated display | Projected display |
| --- | --- | --- |
| exposure absent | Existing legacy view, not labelled as exposure | Existing legacy view |
| COVERAGE_GAPS | Pending / Pendiente: uncovered sections, no numeric validated headline | Number only if server supplies one; otherwise null |
| PENDING_APPROVAL | Pending / Pendiente de aprobacion | Number only if server supplies one; explicitly provisional |
| EVALUATION_PENDING or stale current approval | Pending / Evaluacion pendiente; never display old exposure as current | Only a number supplied by the backend for the current projected basis |
| CALIBRATION_PENDING | Pending / Calibracion pendiente, no invented number | No invented number |
| INSUFFICIENT_EVIDENCE | Unknown / No evaluado (null) | Unknown if null; otherwise provisional |
| valid number, no withholding | Render the number, including a real zero | Render the number, including a real zero |
| unrecognized or missing reason with null | Unknown / No evaluado | Unknown / No evaluado |

The reason is evaluated per pair: if validated is withheld it describes that
withholding; otherwise it describes a withheld projected value. Numeric values
are rendered only as supplied, not reconstructed from a reason. The backend must
return null for a projection whose current basis is not established; a consumer
cannot establish freshness from an older response or a legacy score. Proposed reason
priority where several withholding causes apply: known coverage gaps, approval
pending, stale/missing required evaluation, insufficient evidence, calibration
pending (when otherwise evaluable). A rejected source without an approved
replacement is not pending approval; keep the existing legacy rejection reason
and expose no unsupported exposure. Do not assign a gap to a dimension unless
its attribution is evidenced: the headline may be PENDING while unrelated
unsupported dimensions remain UNKNOWN.

Coverage is separate from exposure: use the existing exact N4 revision/run
read model (`GET /api/v1/projects/{project_id}/documents/{document_id}/n4-findings`
from the documents router mounted under api_v1_prefix). Its `coverage.total`, `coverage.examined`, `coverage.blocked`
and `coverage.windows` describe the scanned sections. The final approval 409
already returns `detail.pending_windows`. Show counts only when the identity and
coverage inventory match; absent coverage is unknown, not zero gaps. Do not
equate blocked windows with all unexamined windows. Do not derive
recall or PDF-original verification from window completion. No extra exposure keys
or aggregated project-coverage number are implied here.

R7 (#1319, merged): consume the existing finding decision's `current.classification`
(severity LOW/MEDIUM/HIGH/CRITICAL, dimension one of the six enum values, either
may be null), `action`, `reviewer_id`, `recorded_at`, `reason`, `event_id` and
`ledger_revision`. A26 must resolve the effective finalized decision for the exact
candidate; a provisional CONFIRMED, CORRECTION_PROPOSED, DISMISSED or NEEDS_INFO
click alone neither changes the validated score nor constitutes mitigation.
G4 must not alter evidence_refs or calculate classification overrides in the browser.

A17 (#1322) is a candidate until CI and independent LV pass. The legacy exact
approved-artifact N8 fallback is not the exposure score. It must not be copied
into `exposure.validated` during evaluation recovery. Calibration and critical-risk
colour thresholds remain decisions for the approved methodology; A22 uses
neutral withheld states, not invented green/red cutoffs.

A22 test fixtures: flag absent/off; exactly six ordered dimensions; genuine zero
vs null; gaps with a supported projection; pending-only findings; stale evaluation
with an old N8 value; no evidence; uncalibrated; correction/confirmation without
mitigation; unknown future reason. Synthetic numeric fixtures are UI tests only.

## Execution and acceptance

A17 uses the existing Celery worker. Publish only after a successful committed final
APPROVE/resume. The dashboard compares the approved revision with persisted evaluation
identity; if stale it enqueues the same idempotent evaluation, never evaluates inline.
Serialize or fence completion so a late old revision cannot publish a current score.
A lost publication is recoverable from the committed approval itself.
No new migration, trigger, Beat, worker or custody layer is proposed.

A26 phase 2 + A18 is one separate PR: persist/read an existing evaluation's exposure and
use effective human classifications; add the feature-flagged response. Unknown values
remain null, including uncalibrated numeric outcomes. Preserve legacy clients.

Acceptance: independent LV and integrated ci-status GREEN. Test lost publication,
duplicate approval and late result; flag off/on, exactly six dimensions, unknowns,
coverage gaps, pending-only findings, corrections without evidence mutation,
and confirmation without mitigation. Do not expose private contract content in tests.
