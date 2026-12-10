"""Synthetic P5 acceptance cases; never load customer contracts or oracles."""

from __future__ import annotations

import io
from copy import deepcopy
from uuid import UUID

import fitz
import pytest
from docx import Document

from src.reporting.application.build_pilot_review_report import (
    CONTROLS,
    ReviewNotAvailable,
    project_review,
    render_docx,
    render_pdf,
)

DOC = str(UUID(int=101))
REV = str(UUID(int=102))
OTHER = str(UUID(int=103))
OTHER_REV = str(UUID(int=104))


def alert(
    index: int,
    *,
    severity: str = "high",
    decision: str = "PENDING",
    doc: str = DOC,
    rev: str = REV,
    control: str = "EPC-01",
) -> dict:
    return {
        "id": str(UUID(int=1000 + index)),
        "message": f"Hallazgo sintético {index:02}",
        "approval_status": decision,
        "severity_status": "PROPOSED_UNVALIDATED",
        "severity_proposed": severity,
        "alert_metadata": {
            "document_id": doc,
            "document_revision_id": rev,
            "document_filename": "Contrato ficticio P5.pdf",
            "epc_control_id": control,
            "finding_type": "RIESGO",
            "description": "Descripción inventada sin datos de cliente.",
            "negotiation_ask": f"Solicitar aclaración ficticia {index:02}.",
            "quotes": [
                {
                    "text": f"Texto artificial de ejemplo {index:02}.",
                    "page": index + 1,
                    "status": "VERIFIED_EXACT",
                }
            ],
        },
    }


def snapshot(items: list[dict], *, expected: int | None = None) -> dict:
    return {
        "items": items,
        "total": len(items),
        "selective_reviews": [
            {
                "document_id": DOC,
                "document_revision_id": REV,
                "finding_count": len(items) if expected is None else expected,
                "control_coverage": [
                    {"epc_control_id": c, "status": "AUSENTE" if c == "EPC-16" else "CUBIERTO"}
                    for c in CONTROLS
                ],
            }
        ],
    }


def report(data: dict):
    return project_review(data, project="Proyecto sintético", document_id=DOC, revision_id=REV)


def rendered_texts(data: dict) -> tuple[str, str]:
    model = report(data)
    pdf = render_pdf(model)
    docx = render_docx(model)
    assert pdf.startswith(b"%PDF-")
    assert docx.startswith(b"PK")
    with fitz.open(stream=pdf, filetype="pdf") as parsed:
        pdf_text = "\n".join(page.get_text() for page in parsed)
        assert len(parsed) >= 3
    word = Document(io.BytesIO(docx))
    word_text = "\n".join(
        [p.text for p in word.paragraphs]
        + [cell.text for table in word.tables for row in table.rows for cell in row.cells]
    )
    return pdf_text, word_text


def test_synthetic_38_findings_real_pdf_and_word():
    data = snapshot([alert(i, severity="critical" if i < 6 else "medium") for i in range(38)])
    model = report(data)
    assert not model.warnings
    assert len(model.findings) == 38
    assert len(model.top) == 5
    for text in rendered_texts(data):
        assert "Resumen ejecutivo" in text
        assert "Hallazgos observados: 38; publicados: 38" in text
        assert "Anexo de hallazgos, citas y decisiones" in text
        assert "Texto artificial de ejemplo 37." in text
        assert "Página física 38" in text
        assert "Qué pedir: Solicitar aclaración ficticia 00." in text
        for control in CONTROLS:
            assert control in text


def test_zero_findings_keeps_matrix_and_no_false_risk():
    data = snapshot([])
    model = report(data)
    assert not model.warnings
    assert model.top == []
    assert len(model.coverage) == 20
    for text in rendered_texts(data):
        assert "Hallazgos observados: 0; publicados: 0" in text
        assert "Sin hallazgos observados" in text
        assert "EPC-16" in text and "Ausente" in text


def test_discarded_never_active_even_when_critical_and_annex_keeps_decision():
    discarded = alert(0, severity="critical", decision="REJECTED")
    discarded["alert_metadata"]["selective_review"] = {
        "decision": {"reason": "Motivo ficticio registrado."}
    }
    data = snapshot([discarded, alert(1, decision="APPROVED"), alert(2)])
    data["selective_reviews"][0]["control_coverage"][0]["status"] = "CON_RIESGO"
    model = report(data)
    assert [f.title for f in model.top] == ["Hallazgo sintético 01", "Hallazgo sintético 02"]
    assert len(model.active) == 2
    assert model.coverage[0][2] == "Con riesgo"
    for text in rendered_texts(data):
        executive, annex = text.split("Anexo de hallazgos, citas y decisiones", 1)
        assert "Hallazgo sintético 00" not in executive
        assert "Gravedad de todas las propuestas" in executive
        assert "Riesgos vigentes (incluye propuestas pendientes): Crítica 0" in executive.replace(
            "\n", " "
        )
        assert "Hallazgo sintético 00" in annex
        assert "No procede (descartada)" in annex
        assert "Motivo ficticio registrado." in annex
        assert "Solicitar aclaración ficticia 00." not in annex


def test_exact_document_and_revision_no_cross_contamination():
    current = alert(1)
    wrong_doc = alert(2, doc=OTHER, rev=REV)
    wrong_rev = alert(3, doc=DOC, rev=OTHER_REV)
    data = snapshot([current, wrong_doc, wrong_rev], expected=1)
    model = report(data)
    assert not model.warnings
    assert [f.title for f in model.findings] == ["Hallazgo sintético 01"]
    for text in rendered_texts(data):
        assert "Hallazgo sintético 02" not in text
        assert "Hallazgo sintético 03" not in text
    with pytest.raises(ReviewNotAvailable):
        project_review(data, project="Sintético", document_id=DOC, revision_id=OTHER_REV)


def test_missing_or_duplicate_coverage_is_not_evaluated_and_absent_is_authoritative():
    data = snapshot([alert(0, control="EPC-01")])
    matrix = data["selective_reviews"][0]["control_coverage"]
    matrix.pop(0)
    matrix.append({"epc_control_id": "EPC-02", "status": "CON_RIESGO"})
    matrix[1]["status"] = "NO_APLICA"
    model = report(data)
    assert [r[2] for r in model.coverage[:3]] == ["No evaluado"] * 3
    assert model.coverage[15][2] == "Ausente"
    assert model.warnings


def test_unverified_missing_and_corrected_quote_pages_are_distinct():
    item = alert(0)
    item["alert_metadata"]["quotes"] = [
        {"text": "Frase ficticia corregida.", "page": 7, "status": "PAGE_CORRECTED"},
        {"text": "Frase ficticia sin anclaje.", "page": 8, "status": "NOT_VERIFIED"},
        {"text": "Frase ficticia sin página.", "page": None, "status": "NOT_VERIFIED"},
    ]
    for text in rendered_texts(snapshot([item])):
        assert "Página física 7" in text and "Cita localizada" in text
        assert "Página por confirmar (indicada 8, no verificada)" in text
        assert "Página por confirmar (no disponible)" in text


def test_truncated_counts_and_duplicate_identity_warn_without_resurrecting_discarded():
    rejected = alert(0, decision="REJECTED")
    conflicting = deepcopy(rejected)
    conflicting["approval_status"] = "PENDING"
    data = snapshot([rejected, conflicting], expected=3)
    data["total"] = 4
    model = report(data)
    assert len(model.findings) == 1
    assert not model.active
    assert len(model.warnings) >= 3
    for text in rendered_texts(data):
        assert "Aviso de integridad" in text
        assert "resultados incompletos" in text


def test_no_b1_summary_or_ambiguous_revision_never_invents_coverage():
    data = snapshot([alert(0)])
    data["selective_reviews"].append(deepcopy(data["selective_reviews"][0]))
    model = report(data)
    assert all(row[2] == "No evaluado" for row in model.coverage)
    assert model.expected is None and model.warnings
    with pytest.raises(ReviewNotAvailable):
        report({"items": data["items"], "total": 1})


def test_g6_criterion_2_exact_five_summary_lines_and_separate_human_decisions():
    from src.reporting.application.build_pilot_review_report import _summary

    high = alert(0)
    critical = alert(1, severity="critical")
    rejected = alert(2, severity="critical", decision="REJECTED")
    confirmed = alert(3, decision="APPROVED")
    data = snapshot([high, critical, rejected, confirmed])
    data["selective_reviews"][0]["control_coverage"][0]["status"] = "CON_RIESGO"
    data["selective_reviews"][0]["control_coverage"][1]["status"] = "NO_EVALUADO"
    lines = _summary(report(data))
    assert len(lines) == 5
    assert lines[0].startswith("1. Alcance:") and REV in lines[0]
    assert "Hallazgos observados: 4; publicados: 4" in lines[1]
    assert "Crítica 2, Alta 2" in lines[1]
    assert "Riesgos vigentes (incluye propuestas pendientes): Crítica 1, Alta 2" in lines[1]
    assert "1 con riesgo, 1 ausente, 17 cubierto, 1 no evaluado" in lines[2]
    assert "1 confirmadas, 1 no proceden, 1 requieren decisión y 1 restantes" in lines[3]
    assert "Decisión de adjudicación pendiente del comprador" in lines[4]


def test_g6_criterion_3_priority_order_and_evidence_reference():
    data = snapshot(
        [
            alert(0, control="EPC-20"),
            alert(1, severity="critical", control="EPC-02"),
            alert(2, severity="critical", control="EPC-01"),
            alert(3, control="EPC-01"),
        ]
    )
    model = report(data)
    assert [f.title for f in model.top] == [
        "Hallazgo sintético 02",
        "Hallazgo sintético 01",
        "Hallazgo sintético 03",
        "Hallazgo sintético 00",
    ]
    for text in rendered_texts(data):
        executive, annex = text.split("Anexo de hallazgos, citas y decisiones", 1)
        assert "Véase anexo H-03" in executive
        assert "H-03 · Hallazgo sintético 02" in annex
        assert "Página física 3" in executive and "Página física 3" in annex


def test_g6_criterion_4_matrix_associated_counts_are_not_coverage():
    data = snapshot([alert(0), alert(1, decision="REJECTED"), alert(2, control="")])
    model = report(data)
    assert len(model.coverage_rows) == 20
    assert [row[0] for row in model.coverage_rows] == list(CONTROLS)
    assert model.coverage_rows[0] == ("EPC-01", model.coverage[0][1], "Cubierto", "2")
    assert model.coverage_rows[15][2:] == ("Ausente", "0")
    for text in rendered_texts(data):
        assert "Hallazgos sin control asignado: 1" in text
        assert "Hallazgos asociados" in text.replace("\n", " ")


def test_g6_criterion_5_all_quotes_unknown_and_absence_and_no_control():
    item = alert(0, control="")
    item["alert_metadata"]["finding_type"] = "AUSENCIA"
    item["alert_metadata"]["quotes"] = [
        {"text": "No se exigirá el elemento ficticio.", "page": 2, "status": "VERIFIED_EXACT"},
        {"text": "Texto ficticio no localizado.", "page": None, "status": "NOT_VERIFIED"},
        {"text": "Texto ficticio sin estado.", "page": None},
    ]
    second = alert(1)
    second["alert_metadata"]["quotes"] = []
    for text in rendered_texts(snapshot([item, second])):
        annex = text.split("Anexo de hallazgos, citas y decisiones", 1)[1]
        assert "Sin control asignado" in annex
        assert "Ausencia propuesta por IA; requiere comprobación humana" in annex
        assert "No se exigirá el elemento ficticio." in annex
        assert "Texto propuesto por IA" in annex
        assert "Estado de cita desconocido" in annex
        assert "Sin cita disponible" in annex
        assert REV in annex


@pytest.mark.parametrize("decision", ["PENDING", "APPROVED", "REJECTED"])
def test_g6_criterion_6_human_note_conditional(decision):
    for text in rendered_texts(snapshot([alert(0, decision=decision)])):
        note = text.split("Nota de IA y validación humana", 1)[1].replace("\n", " ")
        if decision == "PENDING":
            assert "No consta todavía una validación humana registrada" in note
            assert "consta revisión humana de hallazgos individuales" not in note
        else:
            assert "consta revisión humana de hallazgos individuales" in note
            assert "Ninguna de estas decisiones equivale a una aprobación del contrato" in note


def test_g6_criterion_7_missing_verified_quote_is_explicit_draft():
    item = alert(0)
    item["alert_metadata"]["quotes"] = [{"text": "", "page": 3, "status": "VERIFIED_EXACT"}]
    model = report(snapshot([item]))
    assert model.warnings
    assert not model.findings[0].quotes[0].located
    for text in rendered_texts(snapshot([item])):
        cover = text.split("Resumen ejecutivo", 1)[0]
        assert "BORRADOR INCOMPLETO" in cover
        annex = text.split("Anexo de hallazgos, citas y decisiones", 1)[1]
        assert "Texto de fuente: No disponible" not in annex
        assert "Texto propuesto por IA" in annex


def test_g6_criterion_8_synthetic_buyer_can_trace_report_quote_to_pdf():
    # Simulate the buyer offline; real P5 acceptance still requires pilot UI.
    with fitz.open() as contract:
        for index in range(3):
            page = contract.new_page()
            page.insert_text((72, 72), f"Texto artificial de ejemplo {index:02}.")
        original = contract.tobytes()
    data = snapshot([alert(0), alert(1, severity="critical"), alert(2)])
    model = report(data)
    top = model.top[0]
    assert top.title == "Hallazgo sintético 01"
    citation = top.quotes[0]
    assert citation.located and citation.page == 2
    with fitz.open(stream=original, filetype="pdf") as source:
        assert citation.text in source[citation.page - 1].get_text()
    for text in rendered_texts(data):
        assert top.title in text and "Página física 2" in text and citation.text in text
        assert "Confidencial" in text
        assert all(control in text for control in CONTROLS)


def test_g6_decisions_follow_published_b1_gate_membership_not_heuristics():
    from src.reporting.application.build_pilot_review_report import _summary

    gated = alert(0)
    gated["alert_metadata"]["hitl_review_row_id"] = str(UUID(int=9999))
    gated["alert_metadata"]["quotes"] = []
    ungated = alert(1)
    ungated["alert_metadata"]["hitl_review_row_id"] = None
    reviewed = alert(2, decision="APPROVED")
    reviewed["alert_metadata"]["hitl_review_row_id"] = str(UUID(int=9999))
    model = report(snapshot([gated, ungated, reviewed]))
    assert [finding.requires_decision for finding in model.findings] == [True, False, False]
    assert "1 confirmadas, 0 no proceden, 1 requieren decisión y 1 restantes" in _summary(model)[3]


def test_enmienda_1_report_distinguishes_human_auto_rejected_and_pending():
    from src.reporting.application.build_pilot_review_report import AI_BANNER, _note, _summary

    gated = alert(0)
    gated["alert_metadata"]["hitl_review_row_id"] = str(UUID(int=9999))
    human = alert(1, decision="APPROVED")
    human["acceptance_source"] = "HUMAN"
    auto = alert(2, decision="APPROVED")
    auto["acceptance_source"] = "AUTO_C2PRO"
    auto_two = alert(3, decision="APPROVED")
    auto_two["acceptance_source"] = "AUTO_C2PRO"
    rejected = alert(4, decision="REJECTED")
    model = report(snapshot([gated, human, auto, auto_two, rejected]))
    assert model.decision_counts == (1, 2, 1, 1)
    assert model.has_auto_accepted and model.human_reviewed
    # Auto-accepted findings count as active risks, but never as human confirmations.
    assert [f.id for f in model.active] == [f.id for f in model.findings if f.decision != "REJECTED"]
    summary = _summary(model)[3]
    assert "1 confirmados por ti · 2 aceptados por C2Pro · 1 no proceden · 1 pendientes de tu decisión" in summary
    note = _note(model)
    assert note.startswith(AI_BANNER)
    assert "Revisión humana: 1 confirmados · 2 aceptados por C2Pro sin revisión humana · 1 no proceden" in note
    assert next(f for f in model.findings if f.id == auto["id"]).decision_label.startswith("Aceptado por C2Pro")
    assert next(f for f in model.findings if f.id == human["id"]).decision_label == "Confirmada"
    for render in (render_pdf, render_docx):
        assert render(model)


def test_enmienda_1_only_auto_accepted_is_not_human_review_and_banner_is_always_in_the_note():
    from src.reporting.application.build_pilot_review_report import AI_BANNER, _note

    auto = alert(0, decision="APPROVED")
    auto["acceptance_source"] = "AUTO_C2PRO"
    model = report(snapshot([auto]))
    assert not model.human_reviewed and model.has_auto_accepted
    assert "0 confirmados · 1 aceptados por C2Pro sin revisión humana · 0 no proceden" in _note(model)
    assert _note(report(snapshot([alert(0)]))).startswith(AI_BANNER)


@pytest.mark.parametrize("phase", [None, "OFERTA", "NEGOCIACION", "FIRMADO", "EJECUCION"])
def test_project_phase_in_both_cover_pages(phase):
    from src.projects.domain.models import ProjectPhase

    value = ProjectPhase(phase) if phase else None
    model = project_review(
        snapshot([]),
        project="Synthetic",
        document_id=DOC,
        revision_id=REV,
        project_phase=value,
    )
    expected = f"Fase: {value.label_es if value else 'No indicada'}"
    with fitz.open(stream=render_pdf(model), filetype="pdf") as pdf:
        assert expected in pdf[0].get_text()
    word = Document(io.BytesIO(render_docx(model)))
    assert expected in [paragraph.text for paragraph in word.paragraphs]
