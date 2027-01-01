"""WP5: N2 offsets and synthetic Gate 0 characterization."""
from pathlib import Path

import pytest
from pypdf import PdfReader

from src.anonymizer.application.anonymization_service import map_span_to_original
from src.anonymizer.domain.pii_detector_service import PiiType


def _redaction(start, end, kind="EMAIL"):
    return {"start": start, "end": end, "text": "x" * (end - start), "type": kind}


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [(0, 3, (0, 3)), (14, 17, (24, 27)), (6, 8, (4, 24)),
     (4, 14, (4, 24)), (2, 6, (2, 24)), (8, 17, (4, 27)),
     (2, 4, (2, 4)), (14, 14, (24, 24))],
)
def test_single_redaction(start, end, expected):
    assert map_span_to_original(start, end, [_redaction(4, 24)]) == expected


def test_adjacent_redactions_and_expansion():
    redactions = [_redaction(2, 11, "DNI"), _redaction(11, 31)]
    assert map_span_to_original(5, 17, redactions) == (2, 31)
    assert map_span_to_original(22, 25, redactions) == (31, 34)
    assert map_span_to_original(12, 12, redactions) == (11, 11)


def test_overlaps_follow_n2_selection():
    redactions = [_redaction(7, 16, "PHONE"), _redaction(4, 24)]
    assert map_span_to_original(14, 17, redactions) == (24, 27)


def test_no_redactions():
    assert map_span_to_original(3, 10, []) == (3, 10)


async def _run_n2(text):
    from src.analysis.adapters.graph.nodes_extended import pii_anonymizer_node

    return await pii_anonymizer_node({"document_text": text, "messages": []})


@pytest.mark.asyncio
async def test_gate0_unchanged_and_deterministic():
    root = Path(__file__).resolve().parents[5]
    pdf = root / "evals/fixtures/gate0/gate0_contract.pdf"
    pages = [page.extract_text() for page in PdfReader(pdf).pages]
    assert len(pages) == 8
    original = "\n".join(pages)
    # The committed Gate 0 PDF contains no supported PII. Full equality
    # protects every amount, currency, date, clause and page number.
    first = await _run_n2(original)
    second = await _run_n2(original)
    assert first["pii_redactions"] == second["pii_redactions"] == []
    assert first["anonymized_text"] == second["anonymized_text"] == original
    assert {kind.name for kind in PiiType} == {"DNI", "EMAIL", "PHONE", "IBAN"}


@pytest.mark.asyncio
async def test_gate0_with_synthetic_pii_reconstructs_exactly():
    root = Path(__file__).resolve().parents[5]
    pdf = root / "evals/fixtures/gate0/gate0_contract.pdf"
    contract = "\n".join(page.extract_text() for page in PdfReader(pdf).pages)
    # Synthetic test values in memory only; do not modify the PDF.
    values = ["12345678Z", "fixture@example.com", "612345678", "GB82WEST12345698765432"]
    prefix = "Contact: " + " / ".join(values) + "\n"
    original = prefix + contract
    first = await _run_n2(original)
    second = await _run_n2(original)
    expected = "Contact: " + " / ".join(["[REDACTED]"] * 4) + "\n" + contract
    assert first["anonymized_text"] == second["anonymized_text"] == expected
    redactions = first["pii_redactions"]
    assert redactions == second["pii_redactions"]
    assert [r["type"] for r in redactions] == ["DNI", "EMAIL", "PHONE", "IBAN"]
    assert [r["text"] for r in redactions] == values
    restored = expected
    delta = 0
    for r in sorted(redactions, key=lambda r: r["start"]):
        left = r["start"] + delta
        assert restored[left:left + 10] == "[REDACTED]"
        restored = restored[:left] + r["text"] + restored[left + 10:]
        # Previously restored replacements have original lengths.
        delta = 0
    assert restored == original
    assert map_span_to_original(len(expected) - len(contract), len(expected), redactions) == (
        len(prefix), len(original)
    )
