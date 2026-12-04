"""Unit tests for the Journey executive PDF (WP JV1-A20). Synthetic data only."""

from __future__ import annotations

import io
import re
from datetime import UTC, datetime

import pytest
from pypdf import PdfReader

from src.reporting.application.build_journey_export import (
    JourneyExportData,
    JourneyFindingRow,
    JourneyGapRow,
    JourneySourceDocument,
    JourneySummaryData,
)
from src.reporting.application.build_journey_pdf import build_journey_pdf_bytes, order_findings

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
JARGON = ["N2", "N4", "N12", "candidate", "ledger", "UUID", "PROPOSED", "CONFIRMED", "DISMISSED",
          "PAGE_LOCATED", "UNVERIFIED", "VERIFIED_N2_PROJECTION", "CRITICAL", "COMPLETE_WITH_GAPS"]
FINDING_UUID = "11111111-2222-3333-4444-555555555555"
REVIEW_UUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
REVIEWER_UUID = "99999999-8888-7777-6666-555555555555"


def _finding(i: int, **kw: object) -> JourneyFindingRow:
    base: dict[str, object] = dict(  # noqa: C408
        finding_id=FINDING_UUID, title=f"Hallazgo sintético {i}", ai_interpretation="x",
        exact_quote=f"El contratista garantizará la obra durante {i} meses.", page=10 + i, clause=f"Cláusula {i}.1",
        dimension="LEGAL", severity="HIGH", decision="CONFIRMED", reviewer=REVIEWER_UUID,
        decided_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC), review_row_id=REVIEW_UUID, source_ordinal=i,
        evidence_status="VERIFIED_N2_PROJECTION",
    )
    base.update(kw)
    return JourneyFindingRow(**base)  # type: ignore[arg-type]


def _summary(**kw: object) -> JourneySummaryData:
    base: dict[str, object] = dict(  # noqa: C408
        project_id=__import__("uuid").uuid4(), project_name="Planta Sintética Norte", project_code="PSN-01",
        status="ACTIVE", global_score=71.26, trusted_score=None, projected_score=None, score_reason="x",
        sub_scores={"SCOPE": 80.0, "BUDGET": None, "TIME": 60.0, "TECHNICAL": None, "LEGAL": 55.55, "QUALITY": None},
        coverage_status="COMPLETE_WITH_GAPS", total_windows=10, examined_windows=7, gap_windows_count=3,
        generated_at=datetime(2026, 12, 3, 9, 30, tzinfo=UTC),
        source_documents=(JourneySourceDocument("Contrato marco", "0123abcd", "f" * 12, "contract"),),
    )
    base.update(kw)
    return JourneySummaryData(**base)  # type: ignore[arg-type]


def _gap(resolution: str, by: str | None = None, reason: str | None = None) -> JourneyGapRow:
    return JourneyGapRow(ordinal=1, failure_kind="UNKNOWN_BLOCK", reason="r", attempts=1, page_start=None,
                         page_end=None, resolution=resolution, closed_reason=reason, closed_by=by, closed_at=None)


def _data(findings: list[JourneyFindingRow] | None = None, **kw: object) -> JourneyExportData:
    fs = findings if findings is not None else [
        _finding(1, severity="LOW", decision="DISMISSED"),
        _finding(2, severity="CRITICAL", decision="PROPOSED", evidence_status="REPORTED_N2_PROJECTION"),
        _finding(3, severity="CRITICAL", decision="CONFIRMED"),
        _finding(4, severity="BOGUS", decision="WEIRD", dimension="NOPE", evidence_status="UNVERIFIED", exact_quote="", page=None),
    ]
    gaps = [_gap("OPEN"), _gap("CLOSED_MANUALLY", "alguien", "motivo"), _gap("CLOSED_MANUALLY")]
    return JourneyExportData(summary=_summary(**kw), findings=fs, gaps=gaps, references=[])


def _pages(data: JourneyExportData) -> list[str]:
    reader = PdfReader(io.BytesIO(build_journey_pdf_bytes(data)))
    return [p.extract_text() or "" for p in reader.pages]


def test_spanish_sections_and_labels_present() -> None:
    text = "\n".join(_pages(_data()))
    for expected in ["Informe ejecutivo", "Planta Sintética Norte", "03/12/2026 10:30 (hora peninsular)", "Resumen ejecutivo",
                     "Severidad propuesta por IA, sin validar", "Hallazgos principales", "Anexo",
                     "Confirmados", "Descartados", "Pendientes", "Crítica", "Desconocido", "pág. 12 (sugerida; PDF sin verificar)",
                     "pág. 13 (sugerida; PDF sin verificar)", "Contrato marco (Contrato)", "revisión 0123abcd", "El contratista garantizará la obra durante 3 meses."]:
        assert expected in text, expected


def test_n2_verified_quote_does_not_claim_physical_pdf_page_verified() -> None:
    text = "\n".join(_pages(_data()))
    assert "pág. 13 (sugerida; PDF sin verificar)" in text
    assert "pág. 12 (sugerida; PDF sin verificar)" in text
    assert "Cita literal: no disponible" in text


def test_no_score_number_is_ever_printed() -> None:
    data = _data(trusted_score=83.0, projected_score=79.5)
    text = "\n".join(_pages(data))
    assert "Puntuación: No disponible" in text
    for forbidden in ["71.3", "71,3", "83.0", "79.5", "80.0", "60.0", "55.5", "Indicador global", "sin calibrar"]:
        assert forbidden not in text, forbidden


def test_waived_gaps_never_counted_as_examined() -> None:
    text = "\n".join(_pages(_data()))
    assert re.search(r"Ventanas examinadas\s*7\b", text)
    assert re.search(r"Brechas abiertas \(sin examinar\)\s*2\b", text)
    assert re.search(r"no cuentan como examinadas\)\s*1\b", text)


def test_no_uuids_or_jargon_and_uuid_in_free_text_redacted() -> None:
    data = _data([_finding(1, title=f"Ref {FINDING_UUID}", clause=REVIEW_UUID)])
    text = "\n".join(_pages(data))
    assert not UUID_RE.search(text)
    assert REVIEWER_UUID not in text
    for token in JARGON:
        assert not re.search(rf"\b{token}\b", text), token
    full = "\n".join(_pages(_data()))
    assert not UUID_RE.search(full)
    for token in JARGON:
        assert not re.search(rf"\b{token}\b", full), token


def test_main_section_limited_to_ten_and_page_budget() -> None:
    findings = [_finding(i, exact_quote="Texto de cita muy largo. " * 60) for i in range(40)]
    pages = _pages(_data(findings))
    annex_start = next(i for i, p in enumerate(pages) if "Anexo: detalle de hallazgos" in p)
    assert annex_start <= 3  # at most 3 report pages precede the annex
    main = "\n".join(pages[:annex_start])
    assert "10. Hallazgo" in main and "11. Hallazgo" not in main
    assert "Se muestran 10 de 40" in main


def test_empty_findings_renders() -> None:
    text = "\n".join(_pages(_data([], coverage_source_status="UNAVAILABLE")))
    assert "No constan hallazgos" in text
    assert "No disponible" in text


def test_source_documents_missing_is_not_invented() -> None:
    text = "\n".join(_pages(_data(source_documents=())))
    assert "Inventario actual de documentos: No disponible" in text
    assert "No se ha acreditado la revisión de origen" in text


def test_current_documents_are_not_misattributed_as_finding_sources() -> None:
    text = "\n".join(_pages(_data([_finding(1, decision="PROPOSED")])))
    assert "Inventario actual de documentos del proyecto" in text
    assert "no acredita que un documento o revisión sea la fuente de cada hallazgo" in text
    assert "hallazgos históricos o sin vínculo" in text
    assert "Contrato marco" in text


def test_source_document_inventory_limit_is_explicit() -> None:
    documents = tuple(JourneySourceDocument(f"Documento {n}", "abcdef12", "a" * 12, "contract") for n in range(50))
    text = "\n".join(_pages(_data([], source_documents=documents)))
    assert "limitado a 50 documentos" in text
    assert "podrían existir otros no mostrados" in text


def test_order_by_severity_then_decision() -> None:
    ordered = order_findings(_data().findings)
    assert [f.title for f in ordered] == [
        "Hallazgo sintético 3", "Hallazgo sintético 2", "Hallazgo sintético 1", "Hallazgo sintético 4"]


@pytest.mark.parametrize("markup", ["<b>x</b> & <i>", "&amp; <unclosed"])
def test_markup_in_user_text_does_not_break_rendering(markup: str) -> None:
    text = "\n".join(_pages(_data([_finding(1, title=markup, exact_quote=markup)])))
    assert "&" in text


def test_dates_are_peninsular_with_utc_only_in_annex_footer() -> None:
    pages = _pages(_data())
    main = "\n".join(p for p in pages if "Anexo: detalle" not in p)
    assert "03/12/2026 10:30 (hora peninsular)" in main
    assert "UTC" not in main
    assert "Informe generado el 03/12/2026 09:30 UTC" in "\n".join(pages)
    summer = _pages(_data(generated_at=datetime(2026, 7, 1, 8, 0, tzinfo=UTC)))
    assert "01/07/2026 10:00 (hora peninsular)" in "\n".join(summer)
