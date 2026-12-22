"""Real Tesseract regression in the existing integration lane that installs OCR."""

import fitz

from src.documents.adapters.parsers import pdf_file_parser
from src.documents.adapters.parsers.composite_file_parser import CompositeFileParser
from tests.fixtures.b12 import LONG_EPC, parse_contract


async def test_real_tesseract_reads_english_and_keeps_currency_and_penalty_pages(tmp_path):
    assert pdf_file_parser.OCR_AVAILABLE, "Install Tesseract with English traineddata"
    assert "eng" in pdf_file_parser.pytesseract.get_languages(config="")
    scan = tmp_path / "epc-scan.pdf"
    with fitz.open(LONG_EPC) as native, fitz.open() as scanned:
        for original in native:
            page = scanned.new_page(width=original.rect.width, height=original.rect.height)
            page.insert_image(page.rect, pixmap=original.get_pixmap(dpi=160))
        assert all(not page.get_text().strip() for page in scanned)
        scanned.save(scan, deflate=True)

    parser = CompositeFileParser.create()
    parser.pdf_parser = pdf_file_parser.PDFFileParser(ocr_language="eng")
    payload = await parse_contract(scan, parser)
    coverage = payload["document_coverage"]
    assert coverage["source_language"] == "en"
    assert [(row["page"], row["status"]) for row in coverage["page_analysis"]] == [
        (page, "OCR_ONLY") for page in range(1, 11)
    ]
    by_page = {
        page: " ".join(
            " ".join(block["text"].split())
            for block in payload["text_blocks"] if block["page"] == page
        )
        for page in (2, 3, 8, 10)
    }
    assert "EUR 1,200,000.00" in by_page[2]
    assert "USD 25,000.00" in by_page[3]
    assert "liquidated damages of 0.2% per day of delay, capped at 15%" in by_page[8]
    assert "Clause 10: Insurance and Notices" in by_page[10]
