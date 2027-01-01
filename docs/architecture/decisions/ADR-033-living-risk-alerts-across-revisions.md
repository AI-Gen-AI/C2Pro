# ADR-033: Living RISK alerts across document revisions

Status: Accepted (amends the C3b-1 rule "no cross-revision RISK reconciliation")

## Context

C3b-1 materialises an approved artifact once and writes its RISK alerts without reading
earlier alerts, because a RISK finding has no rule id, anchor or detector evidence that the
COHERENCE fingerprint (#828) could use. It recorded the gap as
`RISK_ALERT_RECONCILIATION_REQUIRED`. Result: approving revision B left every alert of
revision A open and added duplicates.

## Decision

When a revision-bound artifact is materialised, the same transaction re-evaluates the live
(open, acknowledged) and dismissed RISK alerts of EARLIER revisions of the SAME document
(`analysis/application/risk_alert_reconciliation.py`). This is not a second COHERENCE
identity system: the identity is the verified source quote (else clause label + title) and it
is scoped to one document.

* quote still in B: alert stays, linked to B's clause; B's duplicate finding is not inserted;
* quote gone: open/acknowledged alerts become `resolved` with "Resuelta por cambio de versión";
* dismissed + clause reappears changed: reopened with the reason; dismissed + unchanged: stays dismissed;
* new finding in B: new alert.

Human decisions are never erased: reviewer columns are untouched and the previous decision is
copied into `alert_metadata.history`. The outcome is stored in
`materialization_detail.alert_reconciliation` and shown on What Changed. No schema change, no
provider call, no retry. The artifact-less (pre-#714) path keeps the qualification.
