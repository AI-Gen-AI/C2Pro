# WP7 review evaluation (draft)

## Scope and reproducibility

This package implements deterministic, offline scoring, private oracle loading,
per-finding XLSX export and an execution/budget controller. It does not import a
provider client, upload documents, read object storage, change product code or
start a paid call. The actual Railway runtime binding is **not implemented**;
this draft is not executable acceptance of the product.

Use the API environment's pinned openpyxl and PyYAML dependencies. From repo root:

```sh
PYTHONPATH="$PWD" python -m pytest -c /dev/null --noconftest -q -o markers=unit \
  apps/api/tests/evals/test_wp7_scoring.py apps/api/tests/evals/test_wp7_private.py
```

The Gate 0 loader reads the existing synthetic YAML, contract problems only.
For other oracles, supply an XLSX and JSON mapping from a restricted directory
outside the checkout. Mapping fields: sheet, header_row, expected_rows, columns.
Each column maps a logical key to a one-based index and exact header.
Logical keys: control, dimension, present, critical, page, clause, anchor,
expected_figures, notes. No case-specific mapping or private oracle is tracked.
Notes are ignored for scoring. Formulas, errors, bad headers, duplicate controls
and wrong row counts fail closed. Ambiguous page references do not become pages.

Presence, location, critical coverage, false critical controls, false critical
absences, invented critical findings, and numeric adjudication are independent
counts. Unknown/conflicting presence never counts as absent. Counts are deduplicated
per oracle identity; false findings cannot earn coverage. Location uses normalized
multiset overlap >= 50% of a nonempty anchor with a verified citation. Matching
clause/page +/-1 is a candidate until explicitly adjudicated; ambiguous Gate 0
matches do not count. Gate 0 and private control oracles have different denominators.
Numeric comparisons require explicit adjudication; no string-to-number guess.
Critical without evidence, unverified citation, or founder false counts as
invented (review with G5; legitimate absence may need separate handling).
The worst per metric is reported with the ordinal, not the mean; incomplete runs
cannot yield a complete worst-of-N report. XLSX outputs are exclusive-create
0600 outside the repo; only aggregate data may be published.

## G2/G5 integration gate

The experiment takes an existing product document ID, project ID, pinned revision,
profile, experiment ID and run count (default three). All runs must have distinct
persisted run IDs and generations. Use the actual product graph selector
review_global_v1, WP4 evidence verification, and the real N4 ledger; do not call
the model directly or simulate product acceptance. Gate 0 is uploaded by UI too.
The private oracle is never an argument to the engine.

The runtime port must assert the exact Railway pilot, engine flag, ledger enabled,
real provider, approved profile, revision/project and G5 approval. Serialize
experiments and keep a durable private experiment/run association including
failed attempts and any automatic initial upload run. Estimate with WP1 using
the same serialized prompt, model/rates and retry policy. Before each launch:
actual ledger spend + conservative next estimate >= 12 USD pauses;
> 15 USD blocks. Unknown or invalid spend/estimate blocks; reservations that
cannot be reconciled are not silently zero. No paid auto-resume. Confirm the
existing tenant/run/per-call caps as additional constraints.

**Blocking product path:** the existing documents reprocess endpoint rejects
non-retryable lifecycle states. Its N4-only pilot variant additionally requires
ERROR, an ANALYSIS/FAILED/fail_retryable predecessor and a specific expiring
scope (apps/api/src/documents/adapters/http/router.py, reprocess_document_endpoint
and reprocess_n4_only_pilot_endpoint). Neither has been established as a lawful
way to run three fresh analyses after a successful review of one pinned revision.
G1/G2 must identify a supported generation/admission path and ledger association;
do not reset SQL state, reuse completed N4 receipts, copy a PDF, or bypass the
processing authority. WP3 and WP4 must be integrated and approved first.
The runtime adapter, end-to-end Railway validation, and human workbook import
are pending. No real evaluation is authorized by this draft.
