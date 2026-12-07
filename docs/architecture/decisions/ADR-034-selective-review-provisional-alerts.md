# ADR-034: Selective HITL review and provisional alerts for the global contract review

**Status:** Proposed. Approved by the founder on 2026-12-08; becomes Accepted when merged.
**Date:** 2026-12-08
**Decision class:** Trust, HITL and canonical-state architecture
**Amends:** ADR-026 (scope of the gate for `review_global_v1`), ADR-020 (routing policy for review findings)
**Related:** ADR-033 (living risk alerts across revisions)

## Context

The global contract review (`C2PRO_N4_ENGINE=review_global_v1`) produces between 30 and 40 findings per contract. Each finding carries:

- a severity proposal;
- a type (RIESGO, INCOHERENCIA or AUSENCIA);
- an EPC control;
- verified quotes;
- a negotiation ask.

Under ADR-026, the whole candidate is gated. Alerts, the summary, coherence and health stay empty until a reviewer has decided every finding. A buyer sees an empty product. Reviewing 38 findings one by one before anything is visible makes the tool impractical. The founder has confirmed that whole-candidate gating was an implementation default, not a product decision.

## Decision

For `review_global_v1` the gate applies **per finding**, not per candidate.

1. **Gated findings.** A finding needs a human decision before it becomes trusted if **any** of the following holds:
   - its proposed severity is CRITICA;
   - its type is INCOHERENCIA (a discrepancy, for example an amount in figures that differs from the amount in words, or contradictory periods between clauses);
   - at least one of its quotes is `NOT_VERIFIED` by the WP4 verifier.
2. **Provisional alerts.** Every finding, gated or not, is materialised as an alert as soon as the run completes. Each alert:
   - is labelled as proposed by AI (`approval_status=PENDING`, `severity_status=PROPOSED_UNVALIDATED`);
   - carries its EPC control, type, quotes with page and verification status, and its negotiation ask.

   These alerts are a provisional read model. They are not trusted ProjectGraph state (ADR-026 §7).
3. **Non-gated findings do not block anything.** ALTA, MEDIA and BAJA findings with verified quotes are shown as "pending confirmation". The user can confirm them or dismiss them ("No procede", with a mandatory reason) from Alertas. Every decision records the actor and a timestamp.
4. **Trusted commit.** Confirming an alert, or approving a gated finding in Revisión, commits that finding exactly once, bound to its candidate hash, as ADR-026 §3–4 requires. A dismissed or rejected finding never becomes trusted.
5. **Trusted aggregates.** Coherence Score and Health remain computed from trusted state only. Until they are, any value shown is labelled provisional, as ADR-026 "Projected Coherence" requires.
6. **The quote guard is never relaxed.** A finding with an unverified quote is always gated (rule 1).

## Consequences

- Alertas, Resumen and the report have content right after analysis.
- The Revisión queue holds only the gated findings, typically fewer than 10 per contract.
- Each alert needs a per-finding commit path and idempotency per (revision, finding hash). Cross-revision reconciliation follows ADR-033.
- The alerts list must show the provisional status without ambiguity.
- The ADR-026 invariants TS-1 and TS-2 still hold at finding granularity.

## Alternatives rejected

- **Keep whole-candidate gating.** The product is empty until a full review is done, and the review takes too long to be practical.
- **Auto-trust every finding.** This breaks the citation-integrity guarantee and lets AI severity proposals stand unreviewed.
- **Gate ALTA as well.** A typical contract would again put 20+ items in the queue. ALTA is visible and confirmable, but not gated.

## Validation

A pilot run on Gate 0 is accepted when all of the following hold:

- alerts appear before any human action;
- Revisión lists only the gated findings;
- confirming or dismissing an alert is audited;
- no Coherence or Health value changes before trusted commits.
