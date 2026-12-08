"""P5: one B1 snapshot, two buyer-readable formats (no inference or AI)."""

from __future__ import annotations

import io
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from xml.sax.saxutils import escape

from docx import Document
from docx.shared import Mm, Pt
from docx.styles.style import _ParagraphStyle
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

CONTROLS = tuple(f"EPC-{n:02}" for n in range(1, 21))
CONTROL_NAMES = (
    "Precio, moneda y revisión de precios",
    "Pagos, hitos, retenciones y garantía de cobro",
    "Garantías y avales",
    "Inicio, plazos y prórrogas",
    "Penalizaciones por demora",
    "Prestaciones garantizadas",
    "Limitación de responsabilidad",
    "Indemnidades",
    "Resolución y cesión",
    "Suspensión ordenada por el cliente",
    "Fuerza mayor y eventos imprevisibles",
    "Modificaciones y reclamaciones",
    "Alcance, emplazamiento e interfaces",
    "Pruebas, recepción y transmisión del riesgo",
    "Periodo de garantía y defectos",
    "Seguros",
    "Confidencialidad, propiedad intelectual y software",
    "Controversias y ley aplicable",
    "Impuestos, permisos y cambios normativos",
    "Documentos del contrato y prelación",
)
COVERAGE_LABELS = {
    "CON_RIESGO": "Con riesgo",
    "AUSENTE": "Ausente",
    "CUBIERTO": "Cubierto",
    "NO_EVALUADO": "No evaluado",
}
SEVERITIES = {"critical": "Crítica", "high": "Alta", "medium": "Media", "low": "Baja"}
DECISIONS = {
    "APPROVED": "Confirmada",
    "REJECTED": "No procede (descartada)",
    "PENDING": "Pendiente",
}
VERIFIED = {"VERIFIED_EXACT", "VERIFIED_NORMALIZED", "PAGE_CORRECTED"}
TYPES = {"RIESGO": "Riesgo", "INCOHERENCIA": "Discrepancia", "AUSENCIA": "Ausencia"}


class ReviewNotAvailable(Exception):
    """No authoritative summary for the requested document/revision."""


def _text(value: object, default: str = "") -> str:
    if isinstance(value, str) and value.strip():
        # Exclude invalid XML control characters, preserving actual citation text.
        return "".join(
            c
            for c in value.strip()
            if ord(c) in (9, 10, 13)
            or 0x20 <= ord(c) <= 0xD7FF
            or 0xE000 <= ord(c) <= 0xFFFD
            or 0x10000 <= ord(c) <= 0x10FFFF
        )
    return default


def _records(value: object) -> list[Mapping[str, Any]]:
    return [v for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []


@dataclass(frozen=True)
class Quote:
    text: str
    page: int | None
    status: str
    ambiguous: bool
    clause: str
    additional_pages: tuple[int, ...]

    @property
    def location(self) -> str:
        if self.page is None:
            return "Página no disponible"
        if self.status in VERIFIED:
            suffix = (
                "; páginas adicionales " + ", ".join(map(str, self.additional_pages))
                if self.additional_pages
                else ""
            )
            return f"Página física {self.page}{suffix}"
        return f"Página indicada {self.page} (no verificada)"

    @property
    def label(self) -> str:
        if self.status in VERIFIED and self.page is not None:
            verification = {
                "VERIFIED_EXACT": "exacta",
                "VERIFIED_NORMALIZED": "normalizada",
                "PAGE_CORRECTED": "página corregida",
            }[self.status]
            return f"Cita localizada ({verification})" + (
                " (varias coincidencias)" if self.ambiguous else ""
            )
        return "Cita no verificada"


@dataclass(frozen=True)
class Finding:
    id: str
    control: str
    title: str
    description: str
    kind: str
    severity: str
    decision: str
    ask: str
    quotes: tuple[Quote, ...]
    decision_reason: str
    reviewed_at: str

    @property
    def active(self) -> bool:
        return self.decision in {"PENDING", "APPROVED"}

    @property
    def severity_label(self) -> str:
        return SEVERITIES.get(self.severity, "Sin evaluar")

    @property
    def decision_label(self) -> str:
        return DECISIONS.get(self.decision, "Decisión no disponible")


@dataclass(frozen=True)
class ReviewReport:
    project: str
    document_id: str
    revision_id: str
    document_name: str
    generated_at: datetime
    findings: tuple[Finding, ...]
    coverage: tuple[tuple[str, str, str], ...]
    expected: int | None
    warnings: tuple[str, ...]

    @property
    def active(self) -> list[Finding]:
        return [f for f in self.findings if f.active]

    @property
    def top(self) -> list[Finding]:
        ranked = sorted(
            self.active,
            key=lambda f: ({"critical": 0, "high": 1}.get(f.severity, 2), f.control),
        )
        return [f for f in ranked if f.severity in {"critical", "high"}][:5]


def _quote(row: Mapping[str, Any]) -> Quote:
    page = row.get("page")
    status = _text(row.get("status"), "NOT_VERIFIED")
    extra_pages = (
        {
            span["page"]
            for span in _records(row.get("original_spans"))
            if type(span.get("page")) is int and span["page"] > 0 and span["page"] != page
        }
        if status in VERIFIED and type(page) is int and page > 0
        else set()
    )
    return Quote(
        _text(row.get("text"), "Texto de cita no disponible"),
        page if type(page) is int and page > 0 else None,
        status,
        row.get("ambiguous") is True,
        _text(row.get("clause")),
        tuple(sorted(extra_pages)),
    )


def project_review(
    snapshot: Mapping[str, Any],
    *,
    project: str,
    document_id: str,
    revision_id: str,
    generated_at: datetime | None = None,
    document_name: str | None = None,
) -> ReviewReport:
    """Select exact B1 identity; never use HITL or infer coverage from findings."""
    reviews = _records(snapshot.get("selective_reviews"))
    selected = [
        r
        for r in reviews
        if r.get("document_id") == document_id and r.get("document_revision_id") == revision_id
    ]
    if not selected:
        raise ReviewNotAvailable
    warnings: list[str] = []
    summary = selected[0] if len(selected) == 1 else {}
    if len(selected) != 1:
        warnings.append("Hay entradas de revisión duplicadas; la cobertura no se puede atribuir.")
    count = summary.get("finding_count")
    expected = count if type(count) is int and count >= 0 else None
    raw_items = snapshot.get("items")
    items = _records(raw_items)
    total = snapshot.get("total")
    if type(total) is not int or total != len(items) or not isinstance(raw_items, list):
        warnings.append("La lista de alertas está incompleta o no cuadra con su total.")
    findings: dict[str, Finding] = {}
    document_name = _text(document_name)
    for row in items:
        metadata = row.get("alert_metadata")
        if not isinstance(metadata, Mapping):
            continue
        if (
            metadata.get("document_id") != document_id
            or metadata.get("document_revision_id") != revision_id
        ):
            continue
        control = _text(metadata.get("epc_control_id"))
        kind = _text(metadata.get("finding_type"))
        if control not in CONTROLS and kind not in TYPES:
            continue
        alert_id = _text(row.get("id"))
        if not alert_id:
            warnings.append("Se omitió una alerta sin identificador.")
            continue
        decision = _text(row.get("approval_status"))
        if decision not in DECISIONS:
            warnings.append(
                "Hay una alerta sin decisión identificable; no se presenta como riesgo vigente."
            )
        severity = (
            row.get("severity")
            if row.get("severity_status") == "ASSESSED"
            else metadata.get("severity_proposed") or row.get("severity_proposed")
        )
        review_meta = metadata.get("selective_review")
        decision_meta = review_meta.get("decision") if isinstance(review_meta, Mapping) else None
        reason = decision_meta.get("reason") if isinstance(decision_meta, Mapping) else None
        finding = Finding(
            alert_id,
            control if control in CONTROLS else "Sin control",
            _text(row.get("message"), "Hallazgo sin título"),
            _text(metadata.get("description")),
            TYPES.get(kind, "Tipo no disponible"),
            _text(severity).lower(),
            decision,
            _text(metadata.get("negotiation_ask"), "No disponible"),
            tuple(_quote(q) for q in _records(metadata.get("quotes"))),
            _text(reason),
            _text(row.get("reviewed_at")),
        )
        if alert_id in findings:
            warnings.append("Hay alertas duplicadas; el recuento no es fiable.")
            # A conflicting duplicate must never resurrect a discarded finding.
            if findings[alert_id].decision == "REJECTED" or decision != "REJECTED":
                continue
        findings[alert_id] = finding
        document_name = document_name or _text(metadata.get("document_filename"))
    if expected is None or expected != len(findings):
        warnings.append(
            "El número de hallazgos observados no coincide con el publicado por el servidor."
        )
    rows = _records(summary.get("control_coverage"))
    matrix: list[tuple[str, str, str]] = []
    for control, name in zip(CONTROLS, CONTROL_NAMES, strict=True):
        matches = [r for r in rows if r.get("epc_control_id") == control]
        raw = matches[0].get("status") if len(matches) == 1 else None
        if not isinstance(raw, str) or raw not in COVERAGE_LABELS:
            raw = "NO_EVALUADO"
            warnings.append("Hay controles sin cobertura válida; se muestran como No evaluado.")
        matrix.append((control, name, COVERAGE_LABELS[raw]))
    return ReviewReport(
        _text(project, "Nombre no disponible"),
        document_id,
        revision_id,
        document_name or "Nombre no disponible",
        generated_at or datetime.now(UTC),
        tuple(findings.values()),
        tuple(matrix),
        expected,
        tuple(dict.fromkeys(warnings)),
    )


def _summary(report: ReviewReport) -> list[str]:
    counts = Counter(f.severity for f in report.active)
    return [
        f"Hallazgos observados: {len(report.findings)}; publicados: "
        f"{report.expected if report.expected is not None else 'no disponible'}.",
        "Riesgos vigentes (incluye propuestas pendientes): "
        + ", ".join(f"{label} {counts[key]}" for key, label in SEVERITIES.items())
        + f", sin evaluar {sum(f.severity not in SEVERITIES for f in report.active)}.",
        f"Confirmadas por una decisión humana registrada: {sum(f.decision == 'APPROVED' for f in report.findings)}.",
        f"Pendientes de confirmación: {sum(f.decision == 'PENDING' for f in report.findings)}.",
        f"No proceden (fuera de riesgos vigentes): {sum(f.decision == 'REJECTED' for f in report.findings)}.",
    ]


NOTE = (
    "La IA propone hallazgos. Una cita localizada no valida la interpretación contractual. "
    "La validación humana se limita a las decisiones registradas; no implica aprobación global "
    "del contrato ni sustituye la revisión profesional."
)
COVERAGE_NOTE = (
    "Cobertura original publicada por el servidor para esta revisión: no se recalcula a partir "
    "de las alertas ni de las decisiones humanas. Un control Con riesgo puede corresponder a "
    "una propuesta posteriormente descartada; no constituye un riesgo vigente por sí solo."
)


def _finding_lines(finding: Finding, *, annex: bool) -> list[str]:
    lines = [
        f"{finding.control} | {finding.kind} | Gravedad {finding.severity_label} | {finding.decision_label}",
    ]
    if finding.description:
        lines.append(finding.description)
    if finding.active:
        lines.append(f"Qué pedir: {finding.ask}")
    if annex:
        if finding.reviewed_at and finding.decision in {"APPROVED", "REJECTED"}:
            lines.append(f"Fecha de decisión registrada: {finding.reviewed_at}")
        if finding.decision_reason:
            lines.append(f"Motivo registrado: {finding.decision_reason}")
        if not finding.quotes:
            lines.append("Sin cita disponible; no se atribuye una página.")
        for quote in finding.quotes:
            locator = f"{quote.location} | {quote.label}"
            if quote.clause:
                locator += f" | Cláusula: {quote.clause}"
            lines.extend([locator, quote.text])
    return lines


def _sections(report: ReviewReport) -> list[tuple[str, list[str]]]:
    """The same ordered content for both renderers."""
    sections = [("Resumen ejecutivo", _summary(report))]
    if report.warnings:
        sections.append(("Aviso de integridad — resultados incompletos", list(report.warnings)))
    sections.append(
        (
            "Riesgos principales — máximo cinco",
            [] if report.top else ["Sin riesgos críticos o altos vigentes observados."],
        )
    )
    sections.extend((f.title, _finding_lines(f, annex=False)) for f in report.top)
    return sections


def _cover(report: ReviewReport) -> list[str]:
    return [
        f"Proyecto: {report.project}",
        f"Documento: {report.document_name}",
        f"Identificador del documento: {report.document_id}",
        f"Revisión: {report.revision_id}",
        f"Generado (UTC): {report.generated_at.astimezone(UTC):%d/%m/%Y %H:%M}",
        "Revisión preadjudicación EPC",
    ]


def _annex(report: ReviewReport) -> list[tuple[str, list[str]]]:
    sections: list[tuple[str, list[str]]] = []
    for f in report.findings:
        sections.append((f.title, _finding_lines(f, annex=True)))
    return sections


def render_pdf(report: ReviewReport) -> bytes:
    output = io.BytesIO()
    styles = getSampleStyleSheet()
    styles["BodyText"].spaceAfter = 6
    styles["Heading2"].keepWithNext = True

    def paragraph(value: str, style: str = "BodyText") -> Paragraph:
        return Paragraph(escape(value).replace("\n", "<br/>"), styles[style])

    story: list[Any] = [
        Spacer(1, 25 * mm),
        paragraph("C2Pro — Informe de revisión contractual", "Title"),
    ]
    story.extend(paragraph(s) for s in _cover(report))
    story.append(PageBreak())
    for title, lines in _sections(report):
        story.append(paragraph(title, "Heading2"))
        story.extend(paragraph(line) for line in lines)
    story.extend(
        [paragraph("Matriz de los 20 controles EPC", "Heading2"), paragraph(COVERAGE_NOTE)]
    )
    table = Table(
        [
            [paragraph(c) for c in row]
            for row in [("Control", "Descripción", "Cobertura"), *report.coverage]
        ],
        colWidths=[25 * mm, 100 * mm, 40 * mm],
        repeatRows=1,
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dce8f1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f6f8")]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.grey),
            ]
        )
    )
    story.extend(
        [table, PageBreak(), paragraph("Anexo de hallazgos, citas y decisiones", "Heading1")]
    )
    if not report.findings:
        story.append(paragraph("Sin hallazgos observados."))
    for title, lines in _annex(report):
        story.append(paragraph(title, "Heading2"))
        story.extend(paragraph(line) for line in lines)
    story.extend([paragraph("Nota de IA y validación humana", "Heading2"), paragraph(NOTE)])

    def footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 9)
        canvas.drawRightString(190 * mm, 12 * mm, f"C2Pro | Página {doc.page}")
        canvas.restoreState()

    SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=19 * mm,
        rightMargin=19 * mm,
        topMargin=18 * mm,
        bottomMargin=20 * mm,
        title="C2Pro - Informe de revisión contractual",
        author="C2Pro",
    ).build(story, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()


def render_docx(report: ReviewReport) -> bytes:
    document = Document()
    section = document.sections[0]
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.left_margin = section.right_margin = Mm(19)
    section.top_margin = section.bottom_margin = Mm(18)
    normal = document.styles["Normal"]
    if isinstance(normal, _ParagraphStyle):
        normal.font.size = Pt(11)
    document.core_properties.title = "C2Pro - Informe de revisión contractual"
    document.core_properties.author = "C2Pro"
    document.add_heading("C2Pro — Informe de revisión contractual", 0)
    for line in _cover(report):
        document.add_paragraph(line)
    for index, (title, lines) in enumerate(_sections(report)):
        heading = document.add_heading(title, 2)
        if index == 0:
            heading.paragraph_format.page_break_before = True
        for line in lines:
            document.add_paragraph(line)
    document.add_heading("Matriz de los 20 controles EPC", 2)
    document.add_paragraph(COVERAGE_NOTE)
    table = document.add_table(rows=0, cols=3)
    table.style = "Light Shading Accent 1"
    for row in [("Control", "Descripción", "Cobertura"), *report.coverage]:
        for cell, value in zip(table.add_row().cells, row, strict=True):
            cell.text = value
    annex_heading = document.add_heading("Anexo de hallazgos, citas y decisiones", 1)
    annex_heading.paragraph_format.page_break_before = True
    if not report.findings:
        document.add_paragraph("Sin hallazgos observados.")
    for title, lines in _annex(report):
        document.add_heading(title, 2)
        for line in lines:
            document.add_paragraph(line)
    document.add_heading("Nota de IA y validación humana", 2)
    document.add_paragraph(NOTE)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()
