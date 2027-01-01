"""WP6 regression tests: synthetic PDFs only, never private contracts."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import fitz
import pytest

from src.documents.adapters.parsers import table_extractor as table_module
from src.documents.adapters.parsers.pdf_file_parser import PDFFileParser
from src.documents.adapters.parsers.source_inventory import inspect_pdf_source_inventory
from src.documents.adapters.parsers.table_extractor import (
    ExtractedTable,
    PyMuPDFTableExtractor,
    configured_table_budgets,
    extract_page_tables,
    summarize_table_timeouts,
)
from src.documents.application.page_span_lineage import (
    read_a9_physical_page_map,
    record_revision_page_spans,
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
    assert not any("Day 365" in b["text"] for b in after
                   if b["page"] == milestone["page"] and b.get("kind") != "table")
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


def test_vector_free_prefilter_does_not_invoke_find_tables():
    page = Mock()
    page.get_drawings.return_value = []
    baseline = [{"page": 1, "text": "No grid", "bbox": (10, 10, 40, 20)}]
    output, info = extract_page_tables(page, baseline, PyMuPDFTableExtractor())
    assert output is baseline
    assert info["status"] == "NO_TABLES"
    page.find_tables.assert_not_called()


def test_expired_budget_does_not_call_extractor_and_late_result_is_discarded(monkeypatch):
    page = Mock()
    extractor = Mock()
    extractor.extract.return_value = [
        ExtractedTable((40, 40, 300, 200), (("A", "B"), ("C", "D"))),
    ]
    baseline = [{"page": 1, "text": "Legacy", "bbox": (10, 10, 40, 20)}]
    monkeypatch.setattr(table_module, "perf_counter", lambda: 5.0)
    output, info = extract_page_tables(page, baseline, extractor, document_deadline=4.0)
    assert output is baseline
    assert info["status"] == "FALLBACK_TIME_BUDGET"
    extractor.extract.assert_not_called()
    ticks = iter([0.0, 0.1, 2.1, 2.2])
    monkeypatch.setattr(table_module, "perf_counter", lambda: next(ticks))
    output, info = extract_page_tables(page, baseline, extractor, page_budget_seconds=2.0)
    assert output is baseline
    assert info["status"] == "FALLBACK_TIME_BUDGET"
    assert info["extracted_tables"] == 0
    extractor.extract.assert_called_once_with(page)


def test_two_tables_preserve_middle_text_and_each_row_once():
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((50, 35), "Introduction")
        for top, prefix in ((60, "A"), (180, "B")):
            for x in (50, 150, 250):
                page.draw_line((x, top), (x, top + 60))
            for y in (top, top + 30, top + 60):
                page.draw_line((50, y), (250, y))
            for x, y, value in ((60, top + 20, prefix + "Item"),
                                (160, top + 20, prefix + "Day"),
                                (60, top + 50, prefix + "1"),
                                (160, top + 50, "30")):
                page.insert_text((x, y), value)
            if prefix == "A":
                page.insert_text((50, 150), "Between tables")
        page.insert_text((50, 270), "Conclusion")
        baseline = PDFFileParser()._extract_page_text_blocks(page, 0)
        output, info = extract_page_tables(page, baseline, PyMuPDFTableExtractor())
        assert info["status"] == "EXTRACTED"
        tables = [b for b in output if b.get("kind") == "table"]
        assert len(tables) == 2
        assert all(b["page"] == 1 for b in tables)
        assert any("| A1 | 30 |" in b["text"] for b in tables)
        assert any("| B1 | 30 |" in b["text"] for b in tables)
        assert [b["text"] for b in output if b.get("kind") != "table"] == [
            "Introduction", "Between tables", "Conclusion"
        ]


@pytest.mark.parametrize("page_value,document_value,expected", [
    ("3.5", "30", (3.5, 30.0)),
    ("nan", "-1", (2.0, 15.0)),
    ("invalid", "inf", (2.0, 15.0)),
    ("0", "0", (2.0, 15.0)),
])
def test_configured_budgets(monkeypatch, page_value, document_value, expected):
    monkeypatch.setenv("C2PRO_TABLES_MAX_SECONDS_PAGE", page_value)
    monkeypatch.setenv("C2PRO_TABLES_MAX_SECONDS", document_value)
    assert configured_table_budgets() == expected


def test_timeout_summary_separates_confirmed_from_unknown_and_complexity():
    rows = [
        {"page": 1, "tables": {"status": "FALLBACK_TIME_BUDGET", "detected_tables": 2}},
        {"page": 2, "tables": {"status": "FALLBACK_TIME_BUDGET", "detected_tables": None}},
        {"page": 3, "tables": {"status": "FALLBACK_TIME_BUDGET", "detected_tables": 0}},
        {"page": 4, "tables": {"status": "FALLBACK_COMPLEXITY_BUDGET", "detected_tables": None}},
        {"page": 5, "tables": {"status": "EXTRACTED", "detected_tables": 1}},
    ]
    assert summarize_table_timeouts(rows) == {
        "confirmed_table_pages_skipped_by_time": 1,
        "confirmed_table_page_numbers": [1],
        "unknown_table_presence_pages_skipped_by_time": 1,
        "unknown_table_presence_page_numbers": [2],
    }


@pytest.mark.asyncio
async def test_parser_passes_configured_budgets(monkeypatch):
    monkeypatch.setenv("C2PRO_N4_ENGINE", "review_global_v1")
    monkeypatch.setenv("C2PRO_TABLES_MAX_SECONDS_PAGE", "3.5")
    monkeypatch.setenv("C2PRO_TABLES_MAX_SECONDS", "30")
    captured = []

    def spy(page, blocks, extractor, *, document_deadline, page_budget_seconds):
        captured.append((document_deadline, page_budget_seconds))
        return blocks, {"status": "NO_TABLES", "detected_tables": 0,
                        "extracted_tables": 0, "elapsed_ms": 0.0}

    from src.documents.adapters.parsers import pdf_file_parser

    monkeypatch.setattr(pdf_file_parser, "extract_page_tables", spy)
    monkeypatch.setattr(pdf_file_parser, "perf_counter", lambda: 10.0)
    await PDFFileParser().extract_text_and_offsets(_gate0())
    assert captured
    assert all(pair == (40.0, 3.5) for pair in captured)
