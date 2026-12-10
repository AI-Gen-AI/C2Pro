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

from src.projects.domain.models import ProjectPhase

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
AUTO_SOURCE = "AUTO_C2PRO"
AI_BANNER = "C2Pro usa IA y puede cometer errores: comprueba las citas antes de decidir."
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
            return "Página por confirmar (no disponible)"
        if self.located:
            suffix = (
                "; páginas adicionales " + ", ".join(map(str, self.additional_pages))
                if self.additional_pages
                else ""
            )
            return f"Página física {self.page}{suffix}"
        return f"Página por confirmar (indicada {self.page}, no verificada)"

    @property
    def label(self) -> str:
        if self.located:
            verification = {
                "VERIFIED_EXACT": "exacta",
                "VERIFIED_NORMALIZED": "normalizada",
                "PAGE_CORRECTED": "página corregida",
            }[self.status]
            return f"Cita localizada ({verification})" + (
                " (varias coincidencias)" if self.ambiguous else ""
            )
        if self.status == "NOT_VERIFIED":
            return "Cita no verificada"
        if self.status not in VERIFIED:
            return "Estado de cita desconocido"
        return "Cita sin página verificable"

    @property
    def located(self) -> bool:
        return self.status in VERIFIED and self.page is not None and bool(self.text)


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
    reviewer: str
    created_at: str
    gate_member: bool | None
    acceptance_source: str = ""

    @property
    def auto_accepted(self) -> bool:
        return self.decision == "APPROVED" and self.acceptance_source == AUTO_SOURCE

    @property
    def active(self) -> bool:
        return self.decision in {"PENDING", "APPROVED"}

    @property
    def requires_decision(self) -> bool:
        if self.decision != "PENDING":
            return False
        # The final B1 wire contract includes the real gate membership.
        # When available it is authoritative, rather than inferring a gate.
        if self.gate_member is not None:
            return self.gate_member
        return (
            self.severity == "critical"
            or self.kind == "Discrepancia"
            or any(q.status == "NOT_VERIFIED" for q in self.quotes)
        )

    @property
    def severity_label(self) -> str:
        return SEVERITIES.get(self.severity, "Sin evaluar")

    @property
    def decision_label(self) -> str:
        if self.auto_accepted:
            return "Aceptado por C2Pro (sin revisión humana)"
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
    project_phase: ProjectPhase | None = None

    @property
    def active(self) -> list[Finding]:
        return [f for f in self.findings if f.active]

    @property
    def ordered(self) -> list[Finding]:
        # Python sort is stable: preserve alert-list ordinal on equal severity/control.
        return sorted(
            self.findings,
            key=lambda f: (
                {"critical": 0, "high": 1, "medium": 2, "low": 3}.get(f.severity, 4),
                f.control if f.control in CONTROLS else "ZZ",
            ),
        )

    @property
    def top(self) -> list[Finding]:
        return [f for f in self.ordered if f.active and f.severity in {"critical", "high"}][:5]

    @property
    def human_reviewed(self) -> bool:
        return any(
            f.decision == "REJECTED" or (f.decision == "APPROVED" and not f.auto_accepted)
            for f in self.findings
        )

    @property
    def has_auto_accepted(self) -> bool:
        return any(f.auto_accepted for f in self.findings)

    @property
    def decision_counts(self) -> tuple[int, int, int, int]:
        """confirmed by a human, accepted by C2Pro, not applicable, awaiting the buyer."""
        return (
            sum(f.decision == "APPROVED" and not f.auto_accepted for f in self.findings),
            sum(f.auto_accepted for f in self.findings),
            sum(f.decision == "REJECTED" for f in self.findings),
            sum(f.requires_decision for f in self.findings),
        )

    @property
    def coverage_rows(self) -> list[tuple[str, str, str, str]]:
        counts = Counter(f.control for f in self.findings)
        return [
            (control, name, status, str(counts[control])) for control, name, status in self.coverage
        ]

    def reference(self, finding: Finding) -> str:
        # Use the exact alert identity; no guessed citation or revision.
        return f"H-{self.findings.index(finding) + 1:02}"


def _quote(row: Mapping[str, Any]) -> Quote:
    page = row.get("page")
    status = _text(row.get("status"), "UNKNOWN")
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
        _text(row.get("text")),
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
    project_phase: ProjectPhase | None = None,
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
        if (
            control not in CONTROLS
            and kind not in TYPES
            and not _text(metadata.get("finding_hash"))
            and row.get("approval_status") not in DECISIONS
        ):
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
        raw_quotes = metadata.get("quotes")
        quote_rows = _records(raw_quotes)
        if not isinstance(raw_quotes, list) or len(quote_rows) != len(raw_quotes):
            warnings.append("Hay registros de citas incompletos o inválidos.")
        quotes = tuple(_quote(q) for q in quote_rows)
        if any(not _text(q.get("text")) for q in quote_rows) or any(
            q.status in VERIFIED and not q.located for q in quotes
        ):
            warnings.append("Hay citas sin texto o sin página que el servidor declara localizada.")
        finding = Finding(
            alert_id,
            control if control in CONTROLS else "Sin control",
            _text(row.get("message"), "Hallazgo sin título"),
            _text(metadata.get("description")),
            TYPES.get(kind, "Tipo no disponible"),
            _text(severity).lower(),
            decision,
            _text(metadata.get("negotiation_ask"), "No disponible"),
            quotes,
            _text(reason),
            _text(row.get("reviewed_at")),
            _text(row.get("reviewed_by")),
            _text(row.get("created_at")),
            bool(_text(metadata.get("hitl_review_row_id")))
            if "hitl_review_row_id" in metadata
            else None,
            _text(row.get("acceptance_source")),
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
    if len(rows) != len(CONTROLS) or any(r.get("epc_control_id") not in CONTROLS for r in rows):
        warnings.append(
            "La matriz de cobertura no contiene exactamente los 20 controles esperados."
        )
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
        project_phase,
    )


def _severity_counts(findings: list[Finding] | tuple[Finding, ...]) -> str:
    counts = Counter(f.severity for f in findings)
    return ", ".join(f"{label} {counts[key]}" for key, label in SEVERITIES.items()) + (
        f", sin evaluar {sum(f.severity not in SEVERITIES for f in findings)}"
    )


def _summary(report: ReviewReport) -> list[str]:
    coverage = Counter(row[2] for row in report.coverage)
    confirmed, auto, rejected, pending_gate = report.decision_counts
    other = len(report.findings) - confirmed - auto - rejected - pending_gate
    unverified = sum(any(not q.located for q in f.quotes) for f in report.findings)
    expected = report.expected if report.expected is not None else "no disponible"
    return [
        f"1. Alcance: revisión de {report.document_name}, versión {report.revision_id}, frente a los 20 controles EPC.",
        f"2. Hallazgos observados: {len(report.findings)}; publicados: {expected}. "
        f"Gravedad de todas las propuestas (incluye descartadas): {_severity_counts(report.findings)}. "
        f"Riesgos vigentes (incluye propuestas pendientes): {_severity_counts(report.active)}.",
        "3. Cobertura: "
        + ", ".join(f"{coverage[label]} {label.lower()}" for label in COVERAGE_LABELS.values())
        + ".",
        (
            f"4. Decisiones: {confirmed} confirmados por ti · {auto} aceptados por C2Pro · "
            f"{rejected} no proceden · {pending_gate} pendientes de tu decisión"
            + (f" · {other} restantes sin decisión" if other else "")
            + f"; {unverified} hallazgos con cita no verificada o desconocida."
        )
        if report.has_auto_accepted
        else f"4. Decisiones: {confirmed} confirmadas, {rejected} no proceden, "
        f"{pending_gate} requieren decisión y {other} restantes sin decisión humana; "
        f"{unverified} hallazgos con cita no verificada o desconocida.",
        "5. Siguiente paso: Decisión de adjudicación pendiente del comprador. "
        "Priorizar las solicitudes de negociación del apartado 2.",
    ]


def _note(report: ReviewReport) -> str:
    if report.has_auto_accepted:
        confirmed, auto, rejected, _ = report.decision_counts
        human = (
            f"Revisión humana: {confirmed} confirmados · {auto} aceptados por C2Pro "
            f"sin revisión humana · {rejected} no proceden. "
            "Los aceptados por C2Pro cuentan como riesgos vigentes pero no han sido validados por una "
            "persona; los hallazgos críticos, discrepancias o con citas no verificadas esperan tu decisión. "
            "Ninguna de estas decisiones equivale a una aprobación del contrato."
        )
    elif report.human_reviewed:
        human = (
            "La revisión ha sido generada con inteligencia artificial y consta revisión humana de "
            "hallazgos individuales. La validación humana se limita a los confirmados; los no "
            "procedentes han sido descartados. Los demás no se consideran validados. "
            "Ninguna de estas decisiones equivale a una aprobación del contrato."
        )
    else:
        human = (
            "La revisión ha sido generada con inteligencia artificial. No consta todavía una "
            "validación humana registrada para esta versión; los resultados son propuestas pendientes "
            "de comprobación."
        )
    return AI_BANNER + " " + human + (
        " La verificación de una cita acredita su localización textual según el estado indicado, "
        "no que la interpretación contractual sea correcta ni que se hayan detectado todos los riesgos. "
        "El informe apoya la negociación y no sustituye la revisión jurídica, técnica y comercial "
        "ni la decisión de adjudicación del comprador."
    )


COVERAGE_NOTE = (
    "Cobertura original publicada por el servidor: no se recalcula a partir de alertas ni decisiones. "
    "Con riesgo: el análisis señala un riesgo; Ausente: falta un elemento esperado; Cubierto: el motor "
    "declara el control cubierto, no aprobado; No evaluado: evaluación insuficiente. Un control Con riesgo "
    "puede corresponder a una propuesta posteriormente descartada; no constituye un riesgo vigente por sí solo."
)


def _locator(quote: Quote) -> str:
    locator = f"{quote.location} | {quote.label}"
    if quote.clause:
        locator += f" | Cláusula: {quote.clause}"
    return locator


def _finding_lines(report: ReviewReport, finding: Finding, *, annex: bool) -> list[str]:
    control = (
        f"{finding.control} — {CONTROL_NAMES[CONTROLS.index(finding.control)]}"
        if finding.control in CONTROLS
        else "Sin control asignado"
    )
    lines = [
        f"Gravedad propuesta: {finding.severity_label} | Control: {control} | Tipo: {finding.kind}",
        f"Riesgo y consecuencia: {finding.description or 'No disponible'}",
    ]
    if finding.kind == "Ausencia":
        lines.append("Ausencia propuesta por IA; requiere comprobación humana.")
    if finding.active:
        lines.append(f"Qué pedir: {finding.ask}")
    elif annex:
        lines.append("Qué pedir: no aplicable como recomendación vigente.")
    if not annex:
        evidence = "; ".join(_locator(q) for q in finding.quotes) or "Sin cita disponible"
        lines.append(f"Evidencia: {evidence} | Véase anexo {report.reference(finding)}.")
    lines.append(f"Decisión humana: {finding.decision_label}")
    if finding.decision_reason:
        lines.append(f"Motivo registrado: {finding.decision_reason}")
    if annex:
        if finding.decision in {"APPROVED", "REJECTED"}:
            if finding.reviewer:
                lines.append(f"Identificador del revisor registrado: {finding.reviewer}")
            if finding.reviewed_at:
                lines.append(f"Fecha de decisión registrada: {finding.reviewed_at}")
        lines.append(f"Evidencia documental (versión {report.revision_id}):")
        if not finding.quotes:
            lines.append(
                "Sin cita disponible; no se atribuye una página. Requiere comprobación humana si procede."
            )
        for quote in finding.quotes:
            label = (
                "Texto de fuente: "
                if quote.located
                else "Texto propuesto por IA — no localizado/verificado: "
            )
            lines.extend([_locator(quote), label + (quote.text or "No disponible")])
    return lines


def _sections(report: ReviewReport) -> list[tuple[str, list[str]]]:
    """The same ordered content for both renderers."""
    sections = [("Resumen ejecutivo", _summary(report))]
    if report.warnings:
        sections.append(("Aviso de integridad — resultados incompletos", list(report.warnings)))
    sections.append(
        (
            "Riesgos principales — máximo cinco",
            []
            if report.top
            else [
                "Sin riesgos críticos o altos vigentes observados. Esto no demuestra que el contrato esté exento de riesgos."
            ],
        )
    )
    sections.extend(
        (f"{i}. {f.title}", _finding_lines(report, f, annex=False))
        for i, f in enumerate(report.top, 1)
    )
    return sections


def _cover(report: ReviewReport) -> list[str]:
    registered = max((f.created_at for f in report.findings if f.created_at), default="")
    lines = [
        "Documento de trabajo para decisión preadjudicación EPC",
        f"Proyecto: {report.project}",
        f"Fase: {report.project_phase.label_es if report.project_phase else 'No indicada'}",
        f"Contrato: {report.document_name}",
        f"Identificador del documento: {report.document_id}",
        f"Versión analizada: {report.revision_id}",
        "Fecha del análisis: No disponible"
        + (f" (última alerta registrada: {registered})" if registered else ""),
        f"Fecha de emisión (UTC): {report.generated_at.astimezone(UTC):%d/%m/%Y %H:%M}",
        "Revisión humana: "
        + (
            "{} confirmados · {} aceptados por C2Pro sin revisión humana · {} no proceden".format(
                *report.decision_counts[:3]
            )
            if report.has_auto_accepted
            else "decisiones individuales registradas"
            if report.human_reviewed
            else "sin decisiones registradas"
        ),
        "Clasificación: Confidencial · uso interno autorizado",
    ]
    if report.warnings:
        lines.extend(["BORRADOR INCOMPLETO", *report.warnings])
    return lines


def _unassigned(report: ReviewReport) -> str | None:
    count = sum(f.control not in CONTROLS for f in report.findings)
    return (
        f"Hallazgos sin control asignado: {count}. Incluidos en el total general y anexo."
        if count
        else None
    )


def _annex(report: ReviewReport) -> list[tuple[str, list[str]]]:
    return [
        (f"{report.reference(f)} · {f.title}", _finding_lines(report, f, annex=True))
        for f in report.ordered
    ]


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
            for row in [
                ("Control", "Descripción", "Cobertura", "Hallazgos asociados"),
                *report.coverage_rows,
            ]
        ],
        colWidths=[22 * mm, 87 * mm, 32 * mm, 24 * mm],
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
    story.append(table)
    unassigned = _unassigned(report)
    if unassigned:
        story.append(paragraph(unassigned))
    story.extend([PageBreak(), paragraph("Anexo de hallazgos, citas y decisiones", "Heading1")])
    if not report.findings:
        story.append(paragraph("Sin hallazgos observados."))
    for title, lines in _annex(report):
        story.append(paragraph(title, "Heading2"))
        story.extend(paragraph(line) for line in lines)
    story.extend(
        [paragraph("Nota de IA y validación humana", "Heading2"), paragraph(_note(report))]
    )

    def footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 9)
        label = "BORRADOR INCOMPLETO | " if report.warnings else ""
        canvas.drawRightString(
            190 * mm,
            12 * mm,
            f"{label}C2Pro | Confidencial | {report.revision_id[:8]} | Página {doc.page}",
        )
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
    table = document.add_table(rows=0, cols=4)
    table.style = "Light Shading Accent 1"
    for row in [
        ("Control", "Descripción", "Cobertura", "Hallazgos asociados"),
        *report.coverage_rows,
    ]:
        for cell, value in zip(table.add_row().cells, row, strict=True):
            cell.text = value
    unassigned = _unassigned(report)
    if unassigned:
        document.add_paragraph(unassigned)
    footer = section.footer.paragraphs[0]
    footer.text = ("BORRADOR INCOMPLETO | " if report.warnings else "") + (
        f"C2Pro | Confidencial | {report.revision_id[:8]}"
    )
    annex_heading = document.add_heading("Anexo de hallazgos, citas y decisiones", 1)
    annex_heading.paragraph_format.page_break_before = True
    if not report.findings:
        document.add_paragraph("Sin hallazgos observados.")
    for title, lines in _annex(report):
        document.add_heading(title, 2)
        for line in lines:
            document.add_paragraph(line)
    document.add_heading("Nota de IA y validación humana", 2)
    document.add_paragraph(_note(report))
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()
