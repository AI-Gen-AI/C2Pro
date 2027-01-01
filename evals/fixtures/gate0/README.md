# Gate 0 "contrato menor" — synthetic EPC known-answer fixture

**Everything in this folder is synthetic.** Parties (Northwind Renewables S.L., Helios Build EPC Ltd.),
the Saltmarsh Flats project, addresses, figures and contract wording are invented for testing and do
not describe any real company, person, project or contract.

## Purpose

Known-answer Gate 0 test for the founder's end-to-end UI walkthrough of Journey V1:
clauses → findings → alerts → HITL approval → score → budget/schedule coherence → export.
The trio contains exactly 13 planted problems (10 contract, 3 cross-document); everything else is
intended to be clean and internally consistent. `gate0_oracle.yaml` is the answer key.

| File | Content |
|---|---|
| `gate0_contract.pdf` | 8-page EPC contract, 20 MWp solar PV, EUR 14,800,000 lump sum, Clauses 1–14 + Schedule of Milestones. Planted P1–P10. |
| `gate0_budget.xlsx` | Bill of Quantities, 22 lines with WBS code/qty/unit/unit price/total. Planted B1 (total EUR 15,350,000) and B2 (O&M year 1 line). |
| `gate0_schedule.xlsx` / `.csv` | 17 activities (identical data), WBS codes matching the BoQ, day numbers + dates from commencement 2027-03-01, predecessors (FS/SS with lags). Planted B3 (Taking-Over day 340). |
| `gate0_oracle.yaml` | Answer key: id, title, category, severity + reason, document, clause, physical PDF page, verbatim anchor quote, related anchors and spreadsheet evidence. |
| `generate_gate0.py` | Deterministic generator + self-verification. |

## Planted problems (summary — the oracle is authoritative)

| ID | Problem | Clause | Severity |
|---|---|---|---|
| P1 | Retention "ten percent (5%)" | 4.3 | MEDIUM |
| P2 | Cross-reference to non-existent Clause 18.4 | 10.4 | LOW |
| P3 | Undefined term "Grid Compliance Certificate" in an obligation | 2.5 | MEDIUM |
| P4 | No Contractor's/Construction All Risks insurance | 9.1 | HIGH |
| P5 | Delay LDs EUR 12,000/day uncapped; 100% liability cap silent on LDs | 6.1 / 13.1 | HIGH |
| P6 | Payment 30 days (4.2) vs 60 days (4.5) | 4.2 / 4.5 | MEDIUM |
| P7 | Time for Completion 300 days vs Taking-Over Day 365 in Schedule of Milestones | 5.1 / Schedule | HIGH |
| P8 | 82% Performance Ratio guarantee with no test procedure or reference conditions | 7.1 | HIGH |
| P9 | Termination for convenience without demobilisation / committed-order compensation | 11.4 | HIGH |
| P10 | Force majeure omits epidemics and governmental action, includes Contractor's own strikes | 12.1 | MEDIUM |
| B1 | BoQ grand total EUR 15,350,000 ≠ Contract Price EUR 14,800,000 | BoQ F28 vs 3.1 | HIGH |
| B2 | BoQ line 8.1 "Operation & Maintenance year 1" outside scope (2.3(c) excludes O&M) | BoQ row 25 vs 2.3 | MEDIUM |
| B3 | Schedule Taking-Over (A17) finishes day 340 > 300-day Time for Completion | A17 vs 5.1 | HIGH |

Severities are from the perspective of a pre-award review for the Contractor/bidder.

## Acceptance criteria (Gate 0)

1. **Contract detection:** ≥ 8 of 10 contract problems (P1–P10) detected, each with the correct
   clause, an evidence quote and the physical PDF page matching the oracle.
2. **Coherence:** 3/3 budget/schedule incoherences (B1, B2, B3) visible in the budget/schedule
   coherence views.
3. **Severity consistency:** each detected problem shows the same severity in Alerts, Review (HITL)
   and Score.
4. Export contains the approved findings with their quotes and pages.

Page convention: physical 1-based page index of the PDF (cover = page 1), computed with pypdf; each
`anchor_quote` is a verbatim substring of that page's `pypdf` `extract_text()` and occurs exactly once
in the document. For B1–B3, `clause`/`page`/`anchor_quote` point to the contract side and `evidence`
locates the spreadsheet cell/row/activity.

## Regenerate / verify

```bash
pip install reportlab pypdf openpyxl pyyaml
python evals/fixtures/gate0/generate_gate0.py          # regenerate in place + self-verify
python evals/fixtures/gate0/generate_gate0.py --check  # build twice in temp dirs, compare SHA-256 with committed files
```

Use `--commencement YYYY-MM-DD --out /tmp/c2pro-plazos-piloto` for the synthetic deadline pilot.
The custom output directory must be private and beneath the system temp directory (typically `/tmp`
on Linux); the default still writes next to the generator. The pilot adds clauses 20.1–20.7,
including the relative deadline in 20.7, without changing the five output filenames.

The generator is deterministic (no randomness, fixed dates, reportlab `invariant=1`, xlsx zip
timestamps and core properties pinned). Built-in verification asserts: 8–10 PDF pages; every oracle
anchor (and related anchor) found verbatim on its stated page and unique in the PDF; BoQ line totals
= qty × unit price and grand total exactly 15,350,000; schedule xlsx == csv; Taking-Over finish day
340 (2028-02-04); every schedule WBS code exists in the BoQ; milestone payments sum to 100%.
Byte-identical output was verified with Python 3.13, reportlab 5.0.1, pypdf 6.17.0, openpyxl 3.1.5,
PyYAML 6.0.3; other library versions may change bytes (and possibly pages) — re-run and review the
oracle diff if hashes change.

## SHA-256

```
dfdb88b8dc7121d0ee62884f7f5bc9d1a6e0ff97b78aa1c868d67091afa13efa  gate0_contract.pdf
ddf96c4a0e05c20905a4dbe6cbace287b1afe41554bbd734fc2b0aabcd24d1aa  gate0_budget.xlsx
27442870c6a24694f186811b5aae0a5ca9559fbdc41e02ac33127f4f65a6e214  gate0_schedule.xlsx
4d1f1928435c93f512e8bc28d277bd6c0ba318bfe07c2ff9644a56425cea691c  gate0_schedule.csv
615ebb8e420ae0ba7c9e74f5a7d9f954eb62aeb0bdf4128fd46b6a0fb5e6b94c  gate0_oracle.yaml
6845d391ffa61ad519e916f9fedfbf79737b5a35b48f78c6b5ae260cc7ede0ae  generate_gate0.py
```
