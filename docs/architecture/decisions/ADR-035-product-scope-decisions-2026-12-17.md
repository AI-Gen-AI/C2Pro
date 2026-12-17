# ADR-035: Product scope decisions for a complete EPC release (2026-12-17)

**Status:** Accepted (founder decision, 2026-12-17).
**Date:** 2026-12-17
**Decision class:** Product scope, index semantics, document formats, AI providers and localisation
**Amends in part:** ADR-009 (index naming and polarity), ADR-018 (Health scope and components), ADR-034 (Amendment 2, exposure index)
**Supersedes in part:** plan decisions D5 (AI provider scope) and D12 (UI language)
**Related:** ADR-026 (trusted-state boundary), ADR-031 (approved schedule baseline), ADR-033 (living risk alerts)

## Context

The product must be finished, functional and robust for any EPC project, not only for the pilot corpus. The only capabilities deferred from this release are procurement management, Stakeholders and RACI.

Three problems remained open after ADR-034 Amendment 2:

- two numbers with opposite polarity (exposure, where higher is worse, and coherence, where higher is better) were shown side by side, which invites misreading;
- the budget model had no definition of "contracted" versus "forecast", so variance could not be computed;
- the format, AI-provider and language scope were set by earlier plan decisions (D5, D12) that no longer match the product goal.

## Decision

1. **Two indices, same polarity (higher = better), no third number.**
   - **Coherence** answers "do contract, budget and schedule agree with each other?". It is relational and needs the document triplet.
   - **Project Health** answers "what was contracted (approved baseline) versus the updated forecast, on schedule, cost and deliverables, plus contractual risk".
   - The ADR-034 Amendment 2 exposure index becomes the contractual-risk component of Health, inverted (health component = 100 minus exposure, per dimension). The validated and projected values of Amendment 2 are kept as they are.
2. **Budget.** The model compares the **contracted** budget (contract price and contract items) with the **updated cost forecast** (the current budget and its new versions). Variance is reported per item and per WBS node. Committed cost and actual cost are deferred together with the procurement module.
3. **Excel formulas.** Formulas in source XLSX files are recalculated server-side. The recalculated value is marked "recalculated" and the source value is kept; it is never discarded.
4. **Triad discrepancies.** A discrepancy between contract, budget and schedule counts in its dimension with reduced weight while it is provisional, and with full weight once a person has confirmed it.
5. **Formats in scope:** PDF, DOCX, XLSX and BC3. MPP, XER and P6 files are deferred.
6. **AI providers for contract review:** OpenAI, Anthropic and Google Gemini, behind one common provider adapter, with per-provider cost control and a comparative evaluation. Contract data may be sent only to providers covered by this decision. This supersedes plan decision D5.
7. **Health is fully in scope.** Baseline approval comes first: the first uploaded budget and schedule are proposed as the baseline, and the user approves them. Health then compares the approved baseline with the updated forecast (ADR-031 applies to the schedule side).
8. **Language.**
   - The UI, messages, reports and model output are in Spanish now, built on a translation catalogue. An English UI is mandatory later.
   - Input documents in English (contracts, budgets, schedules) must be fully supported now. This requirement is mandatory.
   - This supersedes plan decision D12 ("UI in English, no i18n").
9. **Navigation.** Alerts and Review remain separate screens, with the supporting evidence one click away from both. The final tab structure is chosen from two mock-up options. **Status: pending.**

## Consequences

- The UI shows Coherence and Health with the same polarity. Any screen that shows exposure must label it as the contractual-risk component of Health, not as a separate score.
- Budget variance requires the contracted and forecast values to be stored as separate, versioned records. The schema change follows the Alembic authority.
- Excel recalculation adds a server-side formula engine step. Both the source value and the recalculated value are stored and labelled.
- Health's baseline approval becomes a HITL gate. It is audited like other confirmations.
- The provider adapter must expose per-provider cost limits and the comparative evaluation results. Any provider not listed here requires a new decision.
- Localisation work is split: the Spanish translation catalogue is delivered now, and an English UI is a later milestone with no change to the document-language requirement.
- Navigation remains pending until the founder chooses one of the two mock-up options. Until then, no tab structure is considered final.

## Superseded statements

| Source | Statement | Replaced by |
|---|---|---|
| ADR-009 (2026-08-22 amendment) | Coherence Score as one relational input of contract health, not a standalone product index | Decision 1: Coherence is one of two top-level indices, same polarity, next to Health |
| ADR-018 (2026-09-13 amendment) | Six-dimension Health surface with Coherence as its contract-level input and no defined baseline-approval step | Decision 1 and Decision 7: Health includes the inverted contractual-risk component and the baseline approval |
| ADR-034 Amendment 2 | Exposure index shown as a separate number with higher = worse | Decision 1: exposure becomes the contractual-risk component of Health, inverted. Validated and projected values are kept |
| Plan decision D5 | Limited AI provider scope for contract review | Decision 6: OpenAI, Anthropic and Google Gemini behind one adapter |
| Plan decision D12 | UI in English, no i18n | Decision 8: Spanish UI now on a translation catalogue, English UI later, English input documents mandatory now |

ADR-034 itself is not rewritten. Its Amendment 2 remains the source of the exposure rules, and this ADR changes only how that index is presented and aggregated.

## Validation

This ADR is accepted when all of the following hold:

- Coherence and Health are shown with the same polarity and no third score appears;
- budget variance is computed per item and per WBS node from the contracted and forecast values;
- an XLSX file with formulas shows the recalculated value and keeps the source value;
- BC3, DOCX, PDF and XLSX inputs in English are processed end to end;
- Health requires an approved baseline before it compares against the forecast.

## Open items

- Navigation tab structure (Decision 9): pending the founder's choice between the two mock-up options.
