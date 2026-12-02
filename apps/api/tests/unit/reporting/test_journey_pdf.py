"""Synthetic A20 renderer and shared read-model tests."""
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pymupdf
import pytest

from src.reporting.application.build_journey_export import (
    JourneyDocumentRow,
    JourneyExportData,
    JourneyFindingRow,
    JourneyGapRow,
    JourneySummaryData,
    SqlAlchemyJourneyExportSources,
    _parse_windows_for_run,
)
from src.reporting.application.build_journey_pdf import build_journey_pdf_bytes


def _data() -> JourneyExportData:
    document_id = str(uuid4())
    return JourneyExportData(
        summary=JourneySummaryData(
            project_id=uuid4(), project_name="Proyecto sintético", project_code="SYN",
            status="ACTIVE", global_score=98.0, trusted_score=72.0,
            projected_score=61.0, score_reason=None, sub_scores={},
            coverage_status="PARTIAL", total_windows=4, examined_windows=2,
            gap_windows_count=2, generated_at=datetime.now(UTC),
            total_review_items_count=1, exported_findings_count=1,
        ),
        documents=[JourneyDocumentRow(document_id, "contrato.pdf", "contract", "parsed", 1)],
        documents_source_status="AVAILABLE",
        findings=[JourneyFindingRow(
            finding_id="f-1", title="Garantía", ai_interpretation="Propuesta de IA",
            exact_quote="Obligación: <b>literal</b> & 25 €.",
            page=12, clause="11.2", dimension="QUALITY", severity="HIGH",
            decision="CONFIRMED", reviewer="Revisor sintético",
            decided_at=datetime.now(UTC), document_id=document_id,
            evidence_status="VERIFIED_N2_PROJECTION",
        )],
        gaps=[
            JourneyGapRow(2, "HUMAN_WAIVED_GAP", "Gap", 1, 13, 14,
                          "CLOSED_MANUALLY", "Motivo sintético", "Revisor", "2026-12-01",
                          waived_by_ledger=True, closure_kind="HUMAN_WAIVED_GAP"),
            JourneyGapRow(3, "TIMEOUT", "No result", 1, 15, 16, "OPEN", None, None, None),
        ],
        references=[],
    )


def _extract(data: JourneyExportData) -> tuple[str, int]:
    content = build_journey_pdf_bytes(data)
    assert content.startswith(b"%PDF-")
    with pymupdf.open(stream=content, filetype="pdf") as pdf:
        return "\n".join(page.get_text() for page in pdf), len(pdf)


def test_pdf_contains_shared_evidence_and_distinct_coverage() -> None:
    data = _data()
    text, pages = _extract(data)
    assert pages >= 1
    for expected in (
        "Proyecto sintético", "contrato.pdf", "Examinadas por IA: 2",
        "Huecos registrados (incluyen dispensas): 2", "Dispensas en ledger: 1",
        "no examinada por IA", "Motivo sintético", "TIMEOUT",
        "Obligación: <b>literal</b> & 25 €.", "Página: 12", "CONFIRMED",
        "Revisor sintético", "Score validado: 72.0", "Score proyectado: 61.0",
        "sin calibrar", "VERIFIED_N2_PROJECTION", data.documents[0].document_id,
    ):
        assert expected in text
    assert "98.0" not in text


def test_pdf_unknowns_and_unavailable_sources_are_not_zero_or_no_findings() -> None:
    data = _data()
    summary = replace(
        data.summary, trusted_score=None, projected_score=None,
        coverage_source_status="UNAVAILABLE", findings_source_status="ERROR",
        total_windows=0, examined_windows=0, gap_windows_count=0,
    )
    text, _ = _extract(replace(
        data, summary=summary, findings=[], gaps=[], documents=[],
        documents_source_status="ERROR",
    ))
    assert "Score validado: UNKNOWN/PENDING" in text
    assert "Score proyectado: UNKNOWN/PENDING" in text
    assert "[UNAVAILABLE]" in text
    assert "[ERROR]" in text
    assert "Examinadas por IA: 0" not in text
    assert "No hay hallazgos registrados" not in text


def test_pdf_long_literal_spans_pages_without_truncation() -> None:
    data = _data()
    quote = " ".join(["cita sintética"] * 1800) + " FINAL-DE-CITA"
    finding = replace(data.findings[0], exact_quote=quote)
    text, pages = _extract(replace(data, findings=[finding]))
    assert pages > 1
    assert text.count("cita sintética") >= 1700  # line breaks may split the pair
    assert "FINAL-DE-CITA" in text


def test_ledger_waiver_is_never_an_examined_window() -> None:
    status, examined, gap_count, gaps, _ = _parse_windows_for_run(
        [
            {"ordinal": 0, "status": "EXAMINED"},
            {"ordinal": 1, "status": "BLOCKED", "blocked_reason": "HUMAN_WAIVED_GAP"},
        ],
        2, "PARTIAL",
    )
    assert (status, examined, gap_count) == ("PARTIAL", 1, 1)
    assert gaps[0].waived_by_ledger


@pytest.mark.asyncio
async def test_documents_query_is_tenant_and_project_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    project_id, tenant_id, document_id = uuid4(), uuid4(), uuid4()
    source = SqlAlchemyJourneyExportSources(None)  # type: ignore[arg-type]

    class Result:
        def mappings(self) -> "Result":
            return self

        def all(self) -> list[dict[str, object]]:
            return [{"id": document_id, "filename": "synthetic.pdf",
                     "document_type": "contract", "upload_status": "parsed", "version": 1}]

    async def read(statement: object, params: dict[str, str]) -> Result:
        sql = str(statement)
        assert "project_id = CAST(:project_id AS uuid)" in sql
        assert "tenant_id = CAST(:tenant_id AS uuid)" in sql
        assert params == {"project_id": str(project_id), "tenant_id": str(tenant_id)}
        return Result()

    monkeypatch.setattr(source, "_read", read)
    documents, status = await source._load_documents(project_id, tenant_id)
    assert status == "AVAILABLE"
    assert documents == [JourneyDocumentRow(str(document_id), "synthetic.pdf", "contract", "parsed", 1)]

    async def fail(*args: object) -> Result:
        raise RuntimeError("synthetic read failure")

    monkeypatch.setattr(source, "_read", fail)
    assert await source._load_documents(project_id, tenant_id) == ([], "ERROR")
