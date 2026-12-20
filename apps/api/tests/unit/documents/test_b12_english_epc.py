"""The same synthetic EPC travels through the real parsers and review boundaries."""

from __future__ import annotations

import json
from datetime import date
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import fitz
import pytest
from docx import Document as WordDocument
from openpyxl import Workbook
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

from src.analysis.application.n4_global_review import (
    ReviewEvidenceContext,
    physical_pages,
    process_global_output,
)
from src.analysis.domain.n4_clause_inventory import build_n4_clause_inventory
from src.coherence.cross_document.assembly import assemble_cross_doc_inputs
from src.coherence.cross_document.comparators import (
    contract_vs_budget_total,
    schedule_overruns_deadline,
)
from src.coherence.cross_document.findings import (
    CrossDocFinding,
    CrossDocNotAssessed,
    CrossDocProvisional,
)
from src.coherence.models import Clause as CoherenceClause
from src.coherence.rules_engine.deterministic import PenaltyCapEvaluator
from src.core.ai.review.prompts.review_global_v1 import (
    Quote,
    ReviewGlobalOutput,
    build_system_prompt,
    build_user_prompt,
    load_playbook,
)
from src.core.ai.review.verification import verify_finding
from src.core.tasks.ingestion_tasks import _extract_contract_clauses
from src.documents.adapters.parsers import pdf_file_parser
from src.documents.adapters.parsers.composite_file_parser import CompositeFileParser
from src.documents.application.document_coverage import (
    COVERAGE_METADATA_KEY,
    record_revision_document_coverage,
)
from src.documents.application.page_span_lineage import (
    read_a9_physical_page_map,
    record_revision_page_spans,
)
from src.documents.application.schedule_planned_finish import extract_schedule_planned_finish
from src.documents.domain.contract_clause_reader import penalty_rate_and_cap
from src.documents.domain.models import ClauseType, Document, DocumentStatus, DocumentType
from src.documents.domain.quote_page_locator import PageSpan
from src.documents.domain.source_language import observe_source_language

FIXTURE = Path(__file__).resolve().parents[5] / "evals/fixtures/b12/epc-en.json"
EPC = json.loads(FIXTURE.read_text(encoding="utf-8"))
PENALTY = EPC["clauses"][7][1]


@pytest.fixture
def epc_pdf(tmp_path):
    path = tmp_path / "epc.pdf"
    canvas = Canvas(str(path), pagesize=A4, invariant=1)
    for number, (heading, body) in enumerate(EPC["clauses"], start=1):
        index = (number - 1) % 6
        if index == 0:
            if number > 1:
                canvas.showPage()
            canvas.setFont("Helvetica-Bold", 15)
            canvas.drawString(48, 792, EPC["title"])
        y = 744 - index * 102
        canvas.setFont("Helvetica-Bold", 12)
        canvas.drawString(48, y, f"Clause {number}: {heading}")
        canvas.setFont("Helvetica", 11)
        for line in simpleSplit(body, "Helvetica", 11, 495):
            y -= 16
            canvas.drawString(48, y, line)
    canvas.save()
    return path


async def parse_contract(path, parser=None):
    document = Document(
        uuid4(),
        uuid4(),
        uuid4(),
        DocumentType.CONTRACT,
        path.name,
        DocumentStatus.UPLOADED,
        file_format=path.suffix,
    )
    return await (parser or CompositeFileParser.create()).parse_document_file(document, path)


def source_text(payload):
    return "\n\n".join(block["text"] for block in payload["text_blocks"]).strip()


def clauses_from(payload):
    return _extract_contract_clauses(
        document_id=uuid4(),
        project_id=uuid4(),
        tenant_id=uuid4(),
        parsed_text=source_text(payload),
        parsed_payload=payload,
        revision_id=uuid4(),
    )


async def test_native_ingestion_exposes_the_observed_language(epc_pdf):
    result = await parse_contract(epc_pdf)
    assert result["document_coverage"].get("source_language") == "en"
    revision = uuid4()
    metadata = {}
    record_revision_document_coverage(
        metadata,
        parsed_payload=result,
        revision_id=revision,
        blob_hash=sha256(epc_pdf.read_bytes()).hexdigest(),
    )
    assert metadata[COVERAGE_METADATA_KEY][str(revision)]["source_language"] == "en"
    assert metadata[COVERAGE_METADATA_KEY][str(revision)]["status"] == "UNVERIFIED"


async def test_native_parsing_extracts_all_twelve_numbered_clauses_and_penalty(epc_pdf):
    payload = await parse_contract(epc_pdf)
    clauses = {clause.clause_code: clause for clause in clauses_from(payload)}
    assert {str(i) for i in range(1, 13)} <= clauses.keys()
    penalty = clauses["8"]
    assert PENALTY in " ".join(penalty.full_text.split())
    assert penalty.clause_type == ClauseType.PENALTY
    assert penalty.extracted_entities["daily_penalty_pct"] == pytest.approx(0.002)
    assert penalty.extracted_entities["penalty_cap_pct"] == pytest.approx(0.15)
    assert penalty.extracted_entities["evidence_location"]["page_number"] == 2
    result = PenaltyCapEvaluator().evaluate_v3(
        CoherenceClause(
            id=penalty.clause_code, text=penalty.full_text, data=penalty.extracted_entities
        )
    )
    assert result is not None and result.rule_id == "DET-LEG-PENALTY"
    spanish = "Se aplicará una penalización del 0,2% por día de retraso, con un máximo del 15%."
    assert penalty_rate_and_cap(spanish) == penalty_rate_and_cap(penalty.full_text)


async def test_scanned_contract_uses_available_eng_and_preserves_source_page(epc_pdf, tmp_path):
    pytesseract = pdf_file_parser.pytesseract
    if not pdf_file_parser.OCR_AVAILABLE or "eng" not in pytesseract.get_languages(config=""):
        pytest.skip("Tesseract and the eng traineddata are needed for the raster fixture")
    scan = tmp_path / "epc-scan.pdf"
    with fitz.open(epc_pdf) as native, fitz.open() as scanned:
        for original in native:
            page = scanned.new_page(width=original.rect.width, height=original.rect.height)
            page.insert_image(page.rect, pixmap=original.get_pixmap(dpi=160))
        assert all(not page.get_text().strip() for page in scanned)
        scanned.save(scan)
    parser = CompositeFileParser.create()
    parser.pdf_parser = pdf_file_parser.PDFFileParser(ocr_language="eng")
    payload = await parse_contract(scan, parser)
    assert payload["document_coverage"].get("source_language") == "en"
    assert {d["status"] for d in payload["document_coverage"]["page_analysis"]} == {"OCR_ONLY"}
    assert PENALTY in " ".join(source_text(payload).split())


def test_n4_prompt_does_not_request_translation_of_evidence():
    prompt = build_system_prompt()
    assert "no traduzcas" in prompt.lower()
    assert "análisis en español" in prompt.lower()


async def test_n4_real_verifier_accepts_original_english_and_rejects_translated_quote(epc_pdf):
    payload = await parse_contract(epc_pdf)
    pages = [
        "\n\n".join(b["text"] for b in payload["text_blocks"] if b["page"] == n) for n in (1, 2)
    ]
    assert PENALTY in " ".join(build_user_prompt(document_label=EPC["title"], pages=pages).split())
    literal = Quote(text=PENALTY, page=2, clause_ref="8")
    translation = Quote(
        text="El Contratista pagará daños liquidados del 0,2% por día de retraso.",
        page=2,
        clause_ref="8",
    )
    verification = verify_finding(
        [literal, translation],
        dict(enumerate(pages, 1)),
        [],
        analysis="Penalización diaria del 0.2% con tope del 15%.",
    )
    assert verification.cross_check_status == "PARTIAL"
    original, translated = verification.quotes
    assert (original.status, original.actual_page) in {
        ("VERIFIED_EXACT", 2),
        ("VERIFIED_NORMALIZED", 2),
    }
    assert translated.status == "NOT_VERIFIED"
    assert not verification.warnings


async def test_triad_compares_eur_price_without_mislabeling_usd_reimbursement(epc_pdf, tmp_path):
    extracted = clauses_from(await parse_contract(epc_pdf))
    contract = next(c for c in extracted if c.clause_code == "2")
    customs = next(c for c in extracted if c.clause_code == "3")
    assert (
        contract.extracted_entities["total_amount"],
        contract.extracted_entities["currency"],
    ) == (1_200_000, "EUR")
    assert "total_amount" not in customs.extracted_entities
    projected = [
        CoherenceClause(
            id=c.clause_code,
            text=c.full_text,
            data={**c.extracted_entities, "document_id": str(c.document_id)},
        )
        for c in extracted
    ]
    total = EPC["budget"]["stated_total"]
    boq = tmp_path / "boq.xlsx"
    book = Workbook()
    book.active.title = "BoQ"
    book.active.append(["Item", "Quantity", "Unit Price", "Total", "Currency"])
    book.active.append(["EPC works", 1, total, total, EPC["budget"]["currency"]])
    book.active.append(["Grand Total", None, None, total, EPC["budget"]["currency"]])
    book.save(boq)
    book.close()
    schedule = tmp_path / "programme.xlsx"
    book = Workbook()
    book.active.title = "Programme"
    book.active.append(["Task", "Start Date", "End Date", "Milestone ID"])
    book.active.append(["Design milestone", date(2027, 3, 15), date(2027, 3, 15), "M1"])
    book.active.append(
        [
            "Completion",
            date(2027, 6, 30),
            date.fromisoformat(EPC["schedule"]["planned_finish"]),
            "M2",
        ]
    )
    book.save(schedule)
    book.close()
    parser = CompositeFileParser.create().excel_parser
    boq_source = await parser.parse_budget(boq, include_evidence=True)
    assert boq_source.stated_total == total
    assert boq_source.currencies == {"EUR"}
    assert boq_source.stated_total_locator == "BoQ!3"
    finish = await extract_schedule_planned_finish(
        parser,
        file_path=schedule,
        file_format=".xlsx",
        document_id=uuid4(),
        revision_id=uuid4(),
        blob_hash=sha256(schedule.read_bytes()).hexdigest(),
    )
    assert finish["date"] == "2027-07-15"
    assert finish["source_locator"].startswith("Programme!")
    budget = CoherenceClause(
        id="boq",
        text="",
        data={
            "stated_total": boq_source.stated_total,
            "budget_currencies": sorted(boq_source.currencies),
        },
    )
    inputs = assemble_cross_doc_inputs([*projected, budget], schedule_planned_finish=finish)
    amount = contract_vs_budget_total(inputs)
    assert isinstance(amount, CrossDocFinding) and amount.delta == pytest.approx(-300_000)
    deadline = schedule_overruns_deadline(inputs)
    assert isinstance(deadline, CrossDocProvisional) and deadline.delta == 15

    mismatched = CoherenceClause(
        id="boq",
        text="",
        data={"stated_total": boq_source.stated_total, "budget_currencies": ["USD"]},
    )
    result = contract_vs_budget_total(assemble_cross_doc_inputs([*projected, mismatched]))
    assert isinstance(result, CrossDocNotAssessed) and result.reason == "CURRENCY_MISMATCH"


async def test_english_docx_uses_the_same_language_observation(tmp_path):
    path = tmp_path / "epc.docx"
    document = WordDocument()
    for number, (heading, body) in enumerate(EPC["clauses"], start=1):
        document.add_heading(f"Clause {number}: {heading}")
        document.add_paragraph(body)
    document.save(path)
    payload = await parse_contract(path)
    assert payload["document_coverage"]["source_language"] == "en"
    assert PENALTY in source_text(payload)


def test_language_observation_abstains_and_keeps_spanish():
    english = " ".join(body for _, body in EPC["clauses"])
    spanish = "El contratista deberá presentar los planos de las obras y el calendario para la revisión del promotor. "
    assert observe_source_language([spanish * 15]) == "es"
    assert observe_source_language([english, spanish * 8]) == "und"
    assert observe_source_language(["EUR 1,200,000.00", "MILESTONE M1", "Clause 7"]) == "und"


async def test_n4_proposal_pipeline_keeps_the_source_quote_and_spanish_analysis(epc_pdf):
    payload = await parse_contract(epc_pdf)
    raw_pages = [
        "\n\n".join(b["text"] for b in payload["text_blocks"] if b["page"] == n) for n in (1, 2)
    ]
    source = "\n\n".join(raw_pages)
    second_start = len(raw_pages[0]) + 2
    pages = physical_pages(
        source, [PageSpan(1, 0, len(raw_pages[0])), PageSpan(2, second_start, len(source))], 2
    )
    inventory = build_n4_clause_inventory(source)
    assert {entry.clause_ref for entry in inventory if entry.language == "EN"} >= {
        str(n) for n in range(1, 13)
    }
    # A deterministic provider response; only lexical proof/anchoring below is real.
    page = raw_pages[1]
    literal = page[
        page.index("The Contractor shall pay liquidated damages") : page.index(
            "of the Contract Price."
        )
        + len("of the Contract Price.")
    ]
    output = ReviewGlobalOutput.model_validate(
        {
            "document_examined_completely": True,
            "examined_page_ranges": [{"page_start": 1, "page_end": 2}],
            "findings": [
                {
                    "finding_type": "RIESGO",
                    "title": "Penalización por retraso",
                    "analysis": "Penalización diaria del 0.2% con tope del 15%.",
                    "quotes": [{"text": literal, "page": 2, "clause_ref": "8"}],
                    "severity": "ALTA",
                    "epc_control_id": "EPC-05",
                    "negotiation_ask": "Reducir el tope.",
                    "sections_reviewed": [],
                }
            ],
            "control_coverage": [],
            "outstanding_references": [],
        }
    )
    result = process_global_output(
        output,
        playbook=load_playbook(),
        source=source,
        pages=pages,
        revision_id=str(uuid4()),
        original=ReviewEvidenceContext(source, pages, [], lambda start, end: (start, end)),
    )
    [proposal] = result.findings.findings
    claim = proposal["claim"]
    assert claim["review_status"] == "PROPOSED"
    assert claim["cross_check_status"] == "VERIFIED"
    assert claim["source_quote"] == literal
    assert claim["risk_reason"] == "Penalización diaria del 0.2% con tope del 15%."
    assert claim["verification_citations"][0]["actual_page"] == 2


@pytest.mark.parametrize(
    ("key", "due"),
    [
        pytest.param("5", date(2027, 3, 15), id="uk-ordinal"),
        pytest.param("6", date(2027, 4, 21), id="us-month-first"),
        pytest.param("7", date(2027, 6, 30), id="completion-statement"),
        pytest.param("9", None, id="relative-event"),
    ],
)
async def test_english_deadline_extraction_on_g1_dependency(epc_pdf, key, due):
    module = pytest.importorskip(
        "src.alerts.domain.contract_deadline", reason="Requires the independent G1 PR #1437"
    )
    payload = await parse_contract(epc_pdf)
    clauses = {c.clause_code: c for c in clauses_from(payload)}
    clause = clauses[key]
    text = clause.full_text
    candidates = module.extract_deadline_candidates(text)
    if key == "7" and not candidates:
        pytest.xfail("G1 #1437 at cd957449: a bare contractual completion date has no deadline cue")
    assert len(candidates) == 1
    (candidate,) = candidates
    assert candidate.due == due
    assert text[candidate.start : candidate.end] == candidate.quote
    assert (candidate.unresolved_reason == "relative_to_event") == (due is None)
    # Map the date occurrence, not the full clause (which can straddle a running page header).
    revision_id = uuid4()
    blob_hash = sha256(epc_pdf.read_bytes()).hexdigest()
    flat = source_text(payload)
    metadata = {"parsed_text_revision_id": str(revision_id), "parsed_text": flat}
    record_revision_page_spans(
        metadata,
        parsed_payload=payload,
        parsed_text=flat,
        revision_id=revision_id,
        blob_hash=blob_hash,
    )
    page_map = read_a9_physical_page_map(
        metadata,
        parsed_text=flat,
        revision=SimpleNamespace(revision_id=revision_id, blob_hash=blob_hash),
    )
    assert page_map is not None
    first = clause.text_start_offset + candidate.start
    last = clause.text_start_offset + candidate.end
    assert flat[first:last] == candidate.quote
    assert {
        span["page"]
        for span in page_map["spans"]
        if span["start_offset"] < last and span["end_offset"] > first
    } == ({1} if key in {"5", "6"} else {2})
