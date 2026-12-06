"""WP6 regression tests: synthetic PDFs only, never private contracts."""
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import fitz
import pytest

from src.documents.adapters.parsers.pdf_file_parser import PDFFileParser
from src.documents.adapters.parsers.source_inventory import inspect_pdf_source_inventory
from src.documents.adapters.parsers.table_extractor import (
    ExtractedTable, PyMuPDFTableExtractor, extract_page_tables,
)
from src.documents.application.page_span_lineage import (
    read_a9_physical_page_map, record_revision_page_spans,
)


def _gate0() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "evals/fixtures/gate0/gate0_contract.pdf"
        if candidate.is_file():
            return candidate
    pytest.fail("Gate 0 fixture not available")


@pytest.mark.asyncio
async def test_gate0_selective_tables_and_physical_page_lineage(monkeypatch):
    path = _gate0()
    monkeypatch.delenv("C2PRO_N4_ENGINE", raising=False)
    before = await PDFFileParser().extract_text_and_offsets(path)
    monkeypatch.setenv("C2PRO_N4_ENGINE", "review_global_v1")
    after = await PDFFileParser().extract_text_and_offsets(path)
    diagnostics = {row["page"]: row["tables"] for row in after.page_diagnostics}
    unchanged = [p for p, d in diagnostics.items() if d["status"] == "NO_TABLES"]
    assert unchanged
    for p in unchanged:
        assert [b for b in after if b["page"] == p] == [b for b in before if b["page"] == p]
    assert all(d["elapsed_ms"] >= 0 for d in diagnostics.values() if d["elapsed_ms"] is not None)
    tables = [b for b in after if b.get("kind") == "table"]
    assert tables
    milestone = next(b for b in tables if "Milestone" in b["text"] and "Target day" in b["text"])
    assert "Day 365" in milestone["text"]
    assert any("M6" in line and "Day 365" in line for line in milestone["text"].splitlines())
    assert any("SCHEDULE OF MILESTONES" in b["text"] and b.get("kind") != "table"
               for b in after if b["page"] == milestone["page"])
    assert not any("Day 365" in b["text"] for b in after if b.get("kind") != "table")
    text = "\n\n".join(b["text"] for b in after).strip()
    rid = uuid4()
    meta = {"parsed_text": text, "parsed_text_revision_id": str(rid)}
    payload = {"file_format": ".pdf", "text_blocks": list(after), "document_coverage": {
        "origin": "pdf_file_parser", "source_inventory": inspect_pdf_source_inventory(path, after),
        "page_analysis": after.page_diagnostics,
    }}
    record_revision_page_spans(meta, parsed_payload=payload, parsed_text=text,
                               revision_id=rid, blob_hash="a" * 64)
    page_map = read_a9_physical_page_map(meta, parsed_text=text,
                                        revision=SimpleNamespace(revision_id=rid, blob_hash="a" * 64))
    assert page_map is not None
    span = next(s for s in page_map["spans"] if s["page"] == milestone["page"])
    assert milestone["text"] in text[span["start_offset"]:span["end_offset"]]
    print("WP6 Gate 0 page metrics:", diagnostics)


@pytest.mark.asyncio
async def test_feature_off_never_invokes_extractor(monkeypatch):
    class Forbidden:
        def extract(self, page):
            pytest.fail("disabled feature invoked extractor")

    monkeypatch.delenv("C2PRO_N4_ENGINE", raising=False)
    path = _gate0()
    expected = await PDFFileParser().extract_text_and_offsets(path)
    actual = await PDFFileParser(table_extractor=Forbidden()).extract_text_and_offsets(path)
    assert actual == expected
    assert actual.page_diagnostics == expected.page_diagnostics
    assert actual.ocr_diagnostics == expected.ocr_diagnostics
    assert not any("tables" in d for d in actual.page_diagnostics)


def test_native_table_extraction_preserves_outside_text_and_rows():
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((50, 35), "Intro outside table")
        for x in (50, 150, 250):
            page.draw_line((x, 60), (x, 120))
        for y in (60, 90, 120):
            page.draw_line((50, y), (250, y))
        for x, y, text in ((60, 80, "Item"), (160, 80, "Day"),
                           (60, 110, "M1"), (160, 110, "30")):
            page.insert_text((x, y), text)
        page.insert_text((50, 150), "Outro outside table")
        baseline = PDFFileParser()._extract_page_text_blocks(page, 0)
        output, info = extract_page_tables(page, baseline, PyMuPDFTableExtractor())
        assert info["status"] == "EXTRACTED"
        table = next(b for b in output if b.get("kind") == "table")
        assert table["text"] == "| Item | Day |\n| --- | --- |\n| M1 | 30 |"
        assert table["page"] == 1
        assert [b["text"] for b in output if b.get("kind") != "table"] == [
            "Intro outside table", "Outro outside table"
        ]


def test_incomplete_candidate_falls_back_without_duplication():
    class Incomplete:
        def extract(self, page):
            return [ExtractedTable((40, 40, 300, 200), (("A", "B"), ("C", "D")))]

    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((60, 70), "Different content")
        baseline = PDFFileParser()._extract_page_text_blocks(page, 0)
        output, info = extract_page_tables(page, baseline, Incomplete())
        assert output is baseline
        assert info["status"] == "FALLBACK_UNSAFE"
        assert info["extracted_tables"] == 0
