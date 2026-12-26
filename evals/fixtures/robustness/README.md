# Synthetic robustness matrix
22 inputs, entirely fictional. Corrupt and password-protected PDFs are separate negative cases to reach 22. Ingestion of the password-protected test PDF without a password must fail explicitly. Regeneration uses random fixture-only encryption values; no embedded credential is needed.
Manifest outcomes are test oracles, not observed C2Pro results. CSV/BC3 must either parse faithfully or report unsupported explicitly; no silent success. Relative dates must not be anchored to an invented date.
Generate in an isolated Python environment: pip install reportlab pillow pymupdf python-docx openpyxl xlsxwriter pyyaml; python generate.py. The manifest hashes describe the generated files, not a promise of byte-identical regeneration.

## Pilot runner (G2 authorization required)
Run offline first: python run_pilot.py (verifies 22 fixture hashes; no network).
Use an isolated environment with pip install -r requirements-runner.txt.
G2 must verify the exact integrated-UAT API origin, tenant, available approved
budget for all 22 cases, no active work and no overlapping run. G2 must provide
22 distinct, empty, synthetic project IDs and a local untracked approval JSON
with fields: approved_by (G2), environment (integrated-uat), base_url (HTTPS API
origin), tenant_id (UUID), approval_ref (traceable decision), expires_utc (ISO
8601 with timezone), manifest_sha256 (offline output), project_ids (mapping
ROB-01 through ROB-22 to UUIDs). The JSON is an operator attestation, not a
cryptographically verified authorization; G2 must verify its contents and target.
Supply the legitimate pilot bearer token through C2PRO_PILOT_TOKEN. Never commit it.
Only after G2 approval: python run_pilot.py --execute --approval /private/g2-approval.json --output /private/robustness-run.csv
No project creation, analysis/reprocess endpoint, automatic retry, redirect or parallel upload.
Poll lifecycle_status: analyzed and review_required are terminal machine outcomes;
HITL is not automatically approved. Intermediate parsed/analysis_pending are not
treated as full completion. Terminal failures are recorded without retry; ambiguous
transport, identity, status, authorization or timeout stops remaining cases.
The exclusive CSV writes one row per case, including NOT_RUN after a stop.
EXPECTED_STATUS evaluates only lifecycle/HTTP expectations; extraction accuracy,
OCR evidence, formulas, dates, currency and error cause need independent comparison
to manifest. Server-side automatic worker retries are not controlled by this
client; G2 must verify configured policy separately.
