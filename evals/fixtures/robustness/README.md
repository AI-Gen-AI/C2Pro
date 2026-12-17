# Synthetic robustness matrix
22 inputs, entirely fictional. Corrupt and password-protected PDFs are separate negative cases to reach 22. The protected file uses the test-only password fixture-only; ingestion without a password must fail explicitly.
Manifest outcomes are test oracles, not observed C2Pro results. CSV/BC3 must either parse faithfully or report unsupported explicitly; no silent success. Relative dates must not be anchored to an invented date.
Generate in an isolated Python environment: pip install reportlab pillow pymupdf python-docx openpyxl xlsxwriter pyyaml; python generate.py. The manifest hashes describe the generated files, not a promise of byte-identical regeneration.
