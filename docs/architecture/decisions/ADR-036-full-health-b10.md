# ADR-036: Full Project Health (B10), pilot thresholds (2026-12-20)

**Status:** Accepted (founder, 2026-12-20) — pilot thresholds. Design only; not implemented.
**Date:** 2026-12-20
**Decision class:** Health scoring, dimension rules, pilot calibration
**References:** ADR-018 (Project Health engine), ADR-029 (WBS governance identity baseline), ADR-031 (approved schedule baseline for temporal comparison), ADR-035 (product scope decisions, Decision 1 and Decision 7)

## Context

In the snapshot flow of `integration/journey-v1` (e12d761d), Risk and Contract are the only dimensions that can score; Documentation and Governance are stored without a score. Under Contract, five clauses fill the coverage component even when they are of little relevance.

B10 measures whether the current forecast meets what was contracted. It gives one score per dimension and access to the data that explains it. Risk does not change.

## Decision

### Common rules

1. **Bands** apply to the unrounded score:
   - healthy: score ≥ 80;
   - watch: 60 ≤ score < 80;
   - at risk: 40 ≤ score < 60;
   - critical: score < 40.
2. **No reliable comparison:** the score is null, the band is "No data" (Sin datos), and an actionable reason is shown (for example, "the latest schedule review is missing"). "Not applicable" requires evidence.
3. Never show zero, 100, or carry the last score forward as if it were current.
4. **Pinned revisions:** at each cut-off, pin the revisions of both sources and keep the locator, the deviation, the parameters and the formula version.
5. **Confidence** is reported separately from the score.
6. **Stale forecast:** if the forecast misses the agreed update cadence, show "forecast expired" (previsión caducada) and a null score.
7. **Baseline rules:**
   - the baseline fixes the approved reference; a new forecast does not change it;
   - only a formal, in-force contractual modification changes what was contracted;
   - an approved internal replanning is shown separately;
   - the original reference is kept, and every baseline change is marked;
   - an improvement caused by a baseline change is never presented as an execution improvement.

### 1. Schedule: will we reach the contractual milestones?

**Inputs:** the due date of each contractual milestone, including the end date, from the contract and signed addenda; the approved baseline schedule per revision (P6 / MS Project) to link milestones; and the expected date from the last validated update as of the cut-off, or the documented actual date if the milestone has already been met. The approved baseline does not replace the signed date and is not confused with the forecast. The ADR-031 rule for Coherence still applies.

**Score:** 100 × max(0; 1 − largest delay / 30), where the largest delay is the maximum number of calendar days of delay, with no offsetting for early milestones. The 30 days are the pilot starting threshold for reaching 0, not a grace period.

*Example:* delays of 0, 9 and 3 days → 70 (watch).

**Null:** if the approved baseline is missing, a mandatory milestone is not linked, or its date cannot be verified. Confirmed delays are still shown.

### 2. Cost: what is the forecast overrun at close?

**Inputs:** the contracted amount from the approved awarded budget (XLSX / BC3), plus signed changes not already included; the forecast amount at close from the latest budget revision or forecast XLSX, for the same scope and with the same tax criterion. The approved baseline fixes line items and currency. A forecast revision does not become a contracted budget. Committed and actual cost are left to Procurement.

**Score:** 100 × max(0; 1 − max(0; (forecast − contracted) / contracted) / 0.10). A saving scores 100, and the deviation is still shown per line item.

*Example:* 10 M€ contracted and 10.6 M€ forecast → +600,000 €, +6 %, score 40 (at risk).

**Null:** no approved baseline, an incomplete total, a contracted amount ≤ 0, or a scope that does not reconcile.

**Not comparable:** different currencies, or currencies that are not homogeneous within one source → "Not comparable", with no conversion and no score.

### 3. Deliverables: what share of the scope will be accepted on time?

**Inputs:** the deliverables and acceptance criteria from the contract, tender documents and contractual deliverables matrix; the WBS approved under ADR-029 fixes identity and scope, not dates. Due dates come from the contractual deliverables matrix in force. The updated deliverables register provides the expected acceptance date; the minutes or certificate provides the actual date once it exists. "Sent" does not equal "accepted".

**Score:** 100 × weight of deliverables on time / total contracted weight. Weight is 3 for critical deliverables and 1 for the rest, fixed in the baseline before measurement.

**Cap:** if any critical deliverable is late, the maximum is 59.

*Example:* 2 critical and 4 normal deliverables; one critical is late → 7/10 = 70, capped at 59 (at risk).

**Null:** incomplete register, unverified dates, or no link to the baseline.

**Not applicable:** if there are no deliverables due, "Not applicable" when that is evidenced.

A scope reduction requires an approved change. An overdue deliverable is not deleted to improve the score.

### 4. Contract v1: replace counting with material controls

On the approved contractual revision, use a versioned EPC list of distinct controls (for example acceptance, penalties, liability and changes). Each applicable control is checked against a clause or annex; weight is 3 if critical and 1 if normal.

**Score:** 100 × compliant weight / applicable weight. A verified critical failure caps the score at 39.

- A verified absence of a required term is a failure.
- An incomplete extraction is unknown.
- If an applicable control has not been evaluated, or its applicability cannot be determined, the score is null.
- If no applicable controls are established, "Not applicable".

Coherence between sources may prove a contractual control failure with evidence. It does not award points for volume and does not penalise an operational deviation a second time.

*Examples:*
- two critical and four normal controls; one normal fails → 9/10 = 90;
- if the only failure is critical → 7/10 = 70, capped at 39.

Duplicating clauses does not change the score.

### Pilot composition

In the pilot, publish the three new scores (Schedule, Cost, Deliverables) and Contract v1 per dimension. The composite keeps its v0 inputs and formula. Thresholds are calibrated during the pilot; trends are not compared across formula versions.

## Pilot calibration and review

The following are approved as **pilot starting values**:

- schedule threshold: 30 days to reach 0;
- cost threshold: 10 % overrun to reach 0;
- caps: 59 for a late critical deliverable, 39 for a verified critical contract failure.

Review plan:

- review the thresholds after 1 to 2 months of real pilot data;
- candidate refinements to evaluate:
  - schedule threshold relative to contract duration (percentage of total term), so that 30 days on a 3-month project is not treated like 30 days on a 2-year project;
  - cost threshold by project size or type, so that a small variance on a small budget does not weigh as much as on a large one;
  - milestone weighting by importance, so that one minor milestone does not sink the score;
- the caps are a business decision and apply only to controls genuinely classified as critical.

## Consequences

- Each new dimension score is null whenever its inputs are incomplete, stale or not comparable; no screen may show a substitute number.
- Revisions and formula versions are stored per cut-off, which the audit trail depends on.
- Baseline changes are marked, so improvements from re-baselining are never reported as execution performance.
- The composite Health keeps v0 inputs during the pilot, so the new scores do not change it yet.

## Status of implementation

Not implemented yet. This ADR is design only. No code, schema or migration change is part of this decision.

## Validation

This ADR is accepted when all of the following hold:

- the four dimension rules above are implemented as specified, including nulls, caps and "Not comparable" handling;
- each score stores its pinned revisions, locator, deviation, parameters and formula version;
- the pilot review after 1 to 2 months of real data has been recorded.

## Open items

- Pilot review after 1 to 2 months of real data (threshold calibration).
- Evaluation of the candidate refinements listed above.
