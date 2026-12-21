"""Gate 0 pilot regression through the production PDF parser and clause splitter."""

import subprocess
import sys
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest

from src.alerts.adapters.persistence.contract_deadlines import _clause_deadlines
from src.alerts.domain.contract_deadline import deadline_identity
from src.core.tasks.ingestion_tasks import _split_contract_clause_rows
from src.documents.adapters.parsers.pdf_file_parser import PDFFileParser


@pytest.mark.asyncio
async def test_numbered_gate0_pilot_clauses_project_with_dates_and_page_evidence(tmp_path):
    root = Path(__file__).resolve().parents[5]
    generator = root / "evals/fixtures/gate0/generate_gate0.py"
    output = tmp_path / "pilot"
    subprocess.run(
        [sys.executable, str(generator), "--commencement", "2027-03-01", "--out", str(output)],
        check=True,
        capture_output=True,
        text=True,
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
            if not quote.startswith(("20.1 ", "20.3 ", "20.7 ")):
                continue
            code = quote.split()[0]
            assert code not in deadlines
            deadlines[code] = deadline
            assert parsed[start:end] == full
            # Reprocessing retains the pre-fix ID offset (after the last heading dot),
            # while evidence now preserves the full numbered source quote.
            legacy_offset = full.index(quote) + len(code) - 1
            assert deadline.id == deadline_identity(revision, clause_id, legacy_offset)
    assert len(deadlines) == 3
    start_deadline = deadlines["20.1"]
    assert start_deadline.due == date(2027, 3, 1)
    assert start_deadline.quote == "20.1  Deadline for Commencement Date is 2027-03-01."
    assert start_deadline.page == start_deadline.page_end == 8
    assert deadlines["20.3"].due == date(2027, 7, 29)
    assert deadlines["20.7"].due is None
    assert deadlines["20.7"].unresolved_reason == "relative_to_event"
