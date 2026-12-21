"""Gate 0 pilot regression through the production PDF parser and clause splitter."""

import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from reportlab.pdfgen.canvas import Canvas

from src.alerts.adapters.persistence.contract_deadlines import _clause_deadlines
from src.alerts.domain.contract_deadline import deadline_identity, extract_deadline_candidates
from src.core.tasks.ingestion_tasks import _split_contract_clause_rows
from src.documents.adapters.parsers.pdf_file_parser import PDFFileParser


@pytest.mark.asyncio
async def test_numbered_gate0_pilot_clauses_project_with_dates_and_page_evidence():
    root = Path(__file__).resolve().parents[5]
    generator = root / "evals/fixtures/gate0/generate_gate0.py"
    # Pytest's configured base lives in the checkout; the generator accepts
    # only its fixture directory or a private directory under the system temp root.
    with tempfile.TemporaryDirectory(prefix="c2pro-gate0-") as temporary_directory:
        output = Path(temporary_directory)
        subprocess.run(
            [sys.executable, str(generator), "--commencement", "2027-03-01", "--out", str(output)],
            check=True,
        )
        blocks = await PDFFileParser().extract_text_and_offsets(output / "gate0_contract.pdf")
    raw = "\n\n".join(block["text"] for block in blocks)
    parsed = raw.strip()
    start = len(raw.lstrip()) - len(raw)
    spans = []
    for block in blocks:
        end = start + len(block["text"])
        spans.append({"start_offset": start, "end_offset": end, "page": block["page"]})
        start = end + 2
    revision = uuid4()
    deadlines = {}
    for full, start, end, _, _ in _split_contract_clause_rows(parsed):
        clause_id = uuid4()
        row = {
            "id": clause_id,
            "title": None,
            "full_text": full,
            "text_start_offset": start,
            "text_end_offset": end,
        }
        for deadline in _clause_deadlines(row, parsed, spans, revision):
            quote = deadline.quote
            if not quote.startswith("20."):
                continue
            code = quote.split()[0]
            assert code not in deadlines
            deadlines[code] = deadline
            assert parsed[start:end] == full
            # Reprocessing retains the pre-fix ID offset (after the last heading dot),
            # while evidence now preserves the full numbered source quote.
            legacy_offset = full.index(quote) + len(code) - 1
            assert deadline.id == deadline_identity(revision, clause_id, legacy_offset)
    assert {code: item.due for code, item in deadlines.items()} == {
        "20.1": date(2027, 3, 1),
        "20.2": date(2027, 4, 30),
        "20.3": date(2027, 7, 29),
        "20.4": date(2027, 10, 17),
        "20.5": date(2027, 12, 6),
        "20.6": date(2028, 2, 29),
        "20.7": None,
    }
    start_deadline = deadlines["20.1"]
    assert start_deadline.due == date(2027, 3, 1)
    assert start_deadline.quote == "20.1  Deadline for Commencement Date is 2027-03-01."
    assert start_deadline.page == start_deadline.page_end == 8
    assert deadlines["20.7"].unresolved_reason == "relative_to_event"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fixed_date", "expected"),
    [
        ("31/12/2025", date(2025, 12, 31)),
        ("30/04/2026", date(2026, 4, 30)),
    ],
)
async def test_synthetic_version_pdf_binds_practical_completion_not_commencement(
    tmp_path, fixed_date, expected
):
    source = tmp_path / "synthetic-version.pdf"
    pdf = Canvas(str(source), invariant=1)
    body = pdf.beginText(52, 742)
    body.textLine("3. - TIME FOR COMPLETION, MILESTONES AND PROGRAMME")
    body.textLine("3.1 The Works shall commence on 01/06/2025 and shall achieve Practical")
    body.textLine(
        f"Completion no later than {fixed_date}, in accordance with the approved programme."
    )
    body.textLine(
        "3.2 The Contractor shall achieve the structural milestone within 120 days of commencement."
    )
    pdf.drawText(body)
    pdf.showPage()
    pdf.save()
    blocks = await PDFFileParser().extract_text_and_offsets(source)
    parsed = "\n\n".join(block["text"] for block in blocks).strip()
    candidates = [
        candidate
        for full, start, _end, _code, _ordinal in _split_contract_clause_rows(parsed)
        for candidate in extract_deadline_candidates(full)
        if parsed[start + candidate.start : start + candidate.end] == candidate.quote
    ]
    fixed = [candidate for candidate in candidates if candidate.due is not None]
    assert [candidate.due for candidate in fixed] == [expected]
    assert "Practical Completion" in fixed[0].quote
    assert (
        "01/06/2025" in fixed[0].quote
    )  # Literal evidence includes prior commencement, but that date is not projected.
    assert any(candidate.unresolved_reason == "relative_to_event" for candidate in candidates)
