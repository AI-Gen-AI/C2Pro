"""TS-P0D-REPORT-005 - Journey executive PDF report (WP JV1-A20).

Renders a Spanish executive PDF for a bid committee from the *same*
``JourneyExportData`` that feeds the Excel workbook (A19). Nothing is queried
or recalculated here: every figure is a presentation of a value already in the
export data, and a value the data does not contain is printed as
"No disponible" - never invented. Scores are deliberately not reproduced
(the exposure score is not part of the export data).

Design rules enforced by this module:
- AI-proposed severity is always labelled "Severidad propuesta por IA, sin validar".
- Human-waived coverage gaps are reported separately and NEVER counted as examined.
- A page from the text projection is always labelled as suggested; this
  export contains no proof of verification against the physical PDF.
- Internal identifiers, raw enum names and pipeline jargon never reach the page:
  enums map to Spanish labels, unknown values to "Desconocido", and anything
  UUID-shaped in free text is redacted.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime
from typing import Final
from uuid import UUID
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    KeepTogether,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from src.reporting.application.build_journey_export import (
    JourneyExportData,
    JourneyExportSources,
    JourneyFindingRow,
    JourneyGapRow,
    JourneySummaryData,
)

UNKNOWN_LABEL: Final[str] = "Desconocido"
NOT_AVAILABLE_LABEL: Final[str] = "No disponible"
SEVERITY_NOTICE: Final[str] = "Severidad propuesta por IA, sin validar"
MAX_MAIN_FINDINGS: Final[int] = 10
MAIN_QUOTE_MAX_CHARS: Final[int] = 320
ANNEX_QUOTE_MAX_CHARS: Final[int] = 1200
TITLE_MAX_CHARS: Final[int] = 300
SHORT_ID_LENGTH: Final[int] = 8
SHORT_HASH_LENGTH: Final[int] = 12

_UUID_RE: Final[re.Pattern[str]] = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_CONTROL_RE: Final[re.Pattern[str]] = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Enum -> Spanish label tables. Keys are the stored (upper-case) values.
_SEVERITY_LABELS: Final[dict[str, str]] = {
    "CRITICAL": "Crítica",
    "HIGH": "Alta",
    "MEDIUM": "Media",
    "LOW": "Baja",
}
_SEVERITY_ORDER: Final[tuple[str, ...]] = ("CRITICAL", "HIGH", "MEDIUM", "LOW")

_DIMENSION_LABELS: Final[dict[str, str]] = {
    "SCOPE": "Alcance",
    "BUDGET": "Presupuesto",
    "TIME": "Plazo",
    "TECHNICAL": "Técnico",
    "LEGAL": "Legal",
    "QUALITY": "Calidad",
}

_DECISION_CONFIRMED: Final[str] = "CONFIRMED"
_DECISION_DISMISSED: Final[str] = "DISMISSED"
# Anything not yet settled by a human counts as pending, with its own label.
_DECISION_LABELS: Final[dict[str, str]] = {
    "CONFIRMED": "Confirmado",
    "DISMISSED": "Descartado",
    "PROPOSED": "Pendiente",
    "NEEDS_INFO": "Pendiente (requiere información)",
    "CORRECTION_PROPOSED": "Pendiente (corrección propuesta)",
}
_PENDING_DECISIONS: Final[frozenset[str]] = frozenset({"PROPOSED", "NEEDS_INFO", "CORRECTION_PROPOSED"})
_DECISION_RANK: Final[dict[str, int]] = {
    "CONFIRMED": 0,
    "CORRECTION_PROPOSED": 1,
    "NEEDS_INFO": 2,
    "PROPOSED": 3,
    "DISMISSED": 4,
}

_COVERAGE_LABELS: Final[dict[str, str]] = {
    "COMPLETE": "Completa",
    "COMPLETE_WITH_GAPS": "Completa con brechas",
    "PARTIAL": "Parcial",
    "INCOMPLETE": "Incompleta",
}

_EVIDENCE_VERIFIED: Final[str] = "VERIFIED_N2_PROJECTION"
_EVIDENCE_REPORTED: Final[str] = "REPORTED_N2_PROJECTION"
_EVIDENCE_LABELS: Final[dict[str, str]] = {
    "VERIFIED_N2_PROJECTION": "Cita coincidente en texto analizado, PDF sin verificar",
    "REPORTED_N2_PROJECTION": "Cita sin verificar en el PDF",
    "UNVERIFIED": "Cita no verificada",
    "PAGE_UNRESOLVED": "Página sin resolver",
}
# Only these rows carry a quote that passed verification AND a located page.
_QUOTE_ELIGIBLE: Final[frozenset[str]] = frozenset({_EVIDENCE_VERIFIED, _EVIDENCE_REPORTED})

_DOCUMENT_TYPE_LABELS: Final[dict[str, str]] = {
    "CONTRACT": "Contrato",
    "SCHEDULE": "Cronograma",
    "BUDGET": "Presupuesto",
    "DRAWING": "Planos",
    "SPECIFICATION": "Especificación",
    "TECHNICAL_SPEC": "Especificación técnica",
    "OTHER": "Otro",
    "WBS": "Estructura de trabajo (WBS)",
}

_WAIVED_RESOLUTION: Final[str] = "CLOSED_MANUALLY"

_NAVY: Final = colors.HexColor("#1F4E78")
_ZEBRA: Final = colors.HexColor("#F2F4F7")
_GRID: Final = colors.HexColor("#D9D9D9")


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def _clean(value: object) -> str:
    """Printable text: no control characters, no UUID-shaped identifiers."""
    text = _CONTROL_RE.sub(" ", str(value))
    return _UUID_RE.sub("[identificador omitido]", text).strip()


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + " […]"


def _para_text(value: object, limit: int | None = None) -> str:
    """Escaped, cleaned text safe to embed in ReportLab paragraph markup."""
    text = _clean(value)
    if limit is not None:
        text = _truncate(text, limit)
    return escape(text)


def _norm(value: object) -> str:
    return str(value or "").strip().upper()


def _label(table: dict[str, str], value: object) -> str:
    return table.get(_norm(value), UNKNOWN_LABEL)


_MADRID: Final[ZoneInfo] = ZoneInfo("Europe/Madrid")


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _format_report_date(value: datetime) -> str:
    """Peninsular (Europe/Madrid) wall-clock time, as the committee reads it."""
    return _aware(value).astimezone(_MADRID).strftime("%d/%m/%Y %H:%M") + " (hora peninsular)"


def _format_utc(value: datetime) -> str:
    return _aware(value).astimezone(UTC).strftime("%d/%m/%Y %H:%M UTC")


def _format_decided_at(value: datetime | str | None) -> str:
    if value is None:
        return "—"
    if isinstance(value, datetime):
        return _aware(value).astimezone(_MADRID).strftime("%d/%m/%Y %H:%M")
    return _clean(value) or "—"


# ---------------------------------------------------------------------------
# Domain presentation helpers (pure functions over the export rows)
# ---------------------------------------------------------------------------

def _severity_rank(finding: JourneyFindingRow) -> int:
    sev = _norm(finding.severity)
    return _SEVERITY_ORDER.index(sev) if sev in _SEVERITY_ORDER else len(_SEVERITY_ORDER)


def _decision_rank(finding: JourneyFindingRow) -> int:
    return _DECISION_RANK.get(_norm(finding.decision), len(_DECISION_RANK))


def order_findings(findings: Sequence[JourneyFindingRow]) -> list[JourneyFindingRow]:
    """Severity first, then human decision; stable for equal keys."""
    return sorted(findings, key=lambda f: (_severity_rank(f), _decision_rank(f)))


def _is_waived(gap: JourneyGapRow) -> bool:
    """A waiver needs an explicit manual closure with an accountable actor and reason."""
    return (
        _norm(gap.resolution) == _WAIVED_RESOLUTION
        and bool(str(gap.closed_by or "").strip())
        and bool(str(gap.closed_reason or "").strip())
    )


def _page_text(finding: JourneyFindingRow) -> str:
    """Page only for a verified, located quote; 'sugerida' unless verified."""
    status = _norm(finding.evidence_status)
    if status not in _QUOTE_ELIGIBLE or finding.page is None or isinstance(finding.page, bool):
        return "pág. no disponible"
    page = _clean(finding.page)
    if not page:
        return "pág. no disponible"
    base = f"pág. {page}"
    # Both proof statuses concern the N2 text projection, not the physical PDF page.
    return f"{base} (sugerida; PDF sin verificar)"


def _quote_text(finding: JourneyFindingRow) -> str | None:
    """The literal quote, only when it passed verification."""
    if _norm(finding.evidence_status) not in _QUOTE_ELIGIBLE:
        return None
    quote = _clean(finding.exact_quote)
    return quote or None


# ---------------------------------------------------------------------------
# Styles & page furniture
# ---------------------------------------------------------------------------

class _Styles:
    def __init__(self) -> None:
        base = getSampleStyleSheet()
        normal = base["Normal"]
        self.body = ParagraphStyle("body", parent=normal, fontName="Helvetica", fontSize=9, leading=12)
        self.small = ParagraphStyle("small", parent=self.body, fontSize=8, leading=10)
        self.cell = ParagraphStyle("cell", parent=self.body, fontSize=7.5, leading=9.5)
        self.cell_bold = ParagraphStyle("cell_bold", parent=self.cell, fontName="Helvetica-Bold", textColor=colors.white)
        self.title = ParagraphStyle(
            "title", parent=self.body, fontName="Helvetica-Bold", fontSize=17, leading=21, textColor=_NAVY
        )
        self.h1 = ParagraphStyle(
            "h1", parent=self.body, fontName="Helvetica-Bold", fontSize=12, leading=15,
            textColor=_NAVY, spaceBefore=8, spaceAfter=4,
        )
        self.finding_title = ParagraphStyle(
            "finding_title", parent=self.body, fontName="Helvetica-Bold", spaceBefore=4,
        )
        self.meta = ParagraphStyle("meta", parent=self.small, textColor=colors.HexColor("#404040"))
        self.quote = ParagraphStyle(
            "quote", parent=self.small, fontName="Helvetica-Oblique", leftIndent=8, textColor=colors.HexColor("#202020"),
        )
        self.note = ParagraphStyle("note", parent=self.small, textColor=colors.HexColor("#595959"))
        self.alert = ParagraphStyle("alert", parent=self.small, textColor=colors.HexColor("#C00000"))


def _footer(project_name: str) -> Callable[[Canvas, BaseDocTemplate], None]:
    short_name = _truncate(_clean(project_name), 60)

    def draw(canvas: Canvas, doc: BaseDocTemplate) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#595959"))
        canvas.drawString(18 * mm, 10 * mm, f"C2Pro · Informe ejecutivo · {short_name}")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Página {doc.page}")
        canvas.restoreState()

    return draw


# ---------------------------------------------------------------------------
# Section builders
# ---------------------------------------------------------------------------

def _table(rows: list[list[Flowable | str]], widths: list[float], *, header: bool = True, zebra: bool = True) -> Table:
    table = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
    style: list[tuple[object, ...]] = [
        ("GRID", (0, 0), (-1, -1), 0.4, _GRID),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
    ]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), _NAVY))
    if zebra:
        for idx in range(1 if header else 0, len(rows)):
            if idx % 2 == 0:
                style.append(("BACKGROUND", (0, idx), (-1, idx), _ZEBRA))
    table.setStyle(TableStyle(style))
    return table


def _header_block(summary: JourneySummaryData, styles: _Styles) -> list[Flowable]:
    code = f" ({_para_text(summary.project_code)})" if summary.project_code else ""
    items: list[Flowable] = [
        Paragraph("Informe ejecutivo de coherencia contractual", styles.title),
        Spacer(1, 3),
        Paragraph(f"<b>Proyecto:</b> {_para_text(summary.project_name)}{code}", styles.body),
        Paragraph(f"<b>Fecha del informe:</b> {_format_report_date(summary.generated_at)}", styles.body),
    ]
    docs = list(summary.source_documents)
    if not docs:
        items.append(
            Paragraph(
                f"<b>Inventario actual de documentos:</b> {NOT_AVAILABLE_LABEL}. "
                "No se ha acreditado la revisión de origen de cada hallazgo.",
                styles.body,
            )
        )
        return items
    items.append(Paragraph(
        "<b>Inventario actual de documentos del proyecto (revisiones vigentes):</b>", styles.body))
    items.append(Paragraph(
        "Este inventario no acredita que un documento o revisión sea la fuente de cada hallazgo. "
        "La procedencia individual solo se considera verificada cuando consta una vinculación explícita; "
        "los hallazgos históricos o sin vínculo siguen pendientes de atribución.", styles.alert))
    if len(docs) >= 50:
        items.append(Paragraph(
            "Aviso: el inventario está limitado a 50 documentos; podrían existir otros no mostrados.",
            styles.alert))
    for doc in docs:
        name = _para_text(doc.label, TITLE_MAX_CHARS) if doc.label else "Documento sin nombre"
        kind = _label(_DOCUMENT_TYPE_LABELS, doc.document_type)
        revision = _para_text(_short_id(doc.revision_id)) or NOT_AVAILABLE_LABEL
        sha = _para_text(_short_id(doc.sha256, SHORT_HASH_LENGTH)) or NOT_AVAILABLE_LABEL
        items.append(Paragraph(
            f"&nbsp;&nbsp;• {name} ({kind}) — revisión {revision} · huella {sha}", styles.small))
    return items


def _short_id(value: str | None, length: int = SHORT_ID_LENGTH) -> str:
    """Short, non-UUID-shaped handle for a revision id or content hash."""
    raw = re.sub(r"[^0-9a-zA-Z]", "", str(value or ""))
    return raw[:length].lower()


def _count_rows(
    counts: Counter[str], ordered_labels: Iterable[tuple[str, str]], unknown: int,
) -> list[list[str]]:
    rows = [[label, str(counts.get(key, 0))] for key, label in ordered_labels]
    if unknown:
        rows.append([UNKNOWN_LABEL, str(unknown)])
    return rows


def _severity_counts(findings: Sequence[JourneyFindingRow]) -> list[list[str]]:
    counts = Counter(_norm(f.severity) for f in findings)
    unknown = sum(n for key, n in counts.items() if key not in _SEVERITY_LABELS)
    return _count_rows(counts, [(k, _SEVERITY_LABELS[k]) for k in _SEVERITY_ORDER], unknown)


def _decision_counts(findings: Sequence[JourneyFindingRow]) -> list[list[str]]:
    counts: Counter[str] = Counter()
    for f in findings:
        key = _norm(f.decision)
        if key in _PENDING_DECISIONS:
            counts["PENDING"] += 1
        elif key in (_DECISION_CONFIRMED, _DECISION_DISMISSED):
            counts[key] += 1
        else:
            counts["UNKNOWN"] += 1
    ordered = [(_DECISION_CONFIRMED, "Confirmados"), (_DECISION_DISMISSED, "Descartados"), ("PENDING", "Pendientes")]
    return _count_rows(counts, ordered, counts.get("UNKNOWN", 0))


def _coverage_rows(summary: JourneySummaryData, gaps: Sequence[JourneyGapRow]) -> list[list[str]]:
    if summary.coverage_source_status != "AVAILABLE":
        return [["Cobertura del análisis contractual", NOT_AVAILABLE_LABEL]]
    waived = sum(1 for g in gaps if _is_waived(g))
    gap_total = max(summary.gap_windows_count, 0)
    waived = min(waived, gap_total)
    open_gaps = gap_total - waived
    return [
        ["Estado de la cobertura", _label(_COVERAGE_LABELS, summary.coverage_status)],
        ["Ventanas del contrato (total)", str(summary.total_windows)],
        ["Ventanas examinadas", str(summary.examined_windows)],
        ["Brechas abiertas (sin examinar)", str(open_gaps)],
        ["Brechas dispensadas por decisión humana (no cuentan como examinadas)", str(waived)],
    ]


def _data_quality_notes(summary: JourneySummaryData, styles: _Styles) -> list[Flowable]:
    notes: list[Flowable] = []
    status = summary.findings_source_status
    if status == "PARTIAL":
        notes.append(Paragraph(
            "Aviso: algunos hallazgos no pudieron verificarse y no se incluyen; el recuento es parcial.", styles.alert))
    elif status != "AVAILABLE":
        notes.append(Paragraph(
            "Aviso: no se pudieron cargar los hallazgos; los recuentos no son fiables.", styles.alert))
    rows_read = (
        summary.review_rows_read_count if summary.review_rows_read_count is not None else summary.exported_findings_count
    )
    if summary.total_review_items_count > rows_read:
        notes.append(Paragraph(
            f"Aviso: se muestran {rows_read} de {summary.total_review_items_count} registros de revisión "
            "(se alcanzó el límite de exportación).", styles.alert))
    return notes


def _summary_block(data: JourneyExportData, styles: _Styles) -> list[Flowable]:
    summary, findings = data.summary, data.findings
    doc_w = 85 * mm
    half = [doc_w - 25 * mm, 25 * mm]
    sev_rows: list[list[Flowable | str]] = [
        [Paragraph("Severidad", styles.cell_bold), Paragraph("Hallazgos", styles.cell_bold)],
        *[[Paragraph(a, styles.cell), Paragraph(b, styles.cell)] for a, b in _severity_counts(findings)],
    ]
    dec_rows: list[list[Flowable | str]] = [
        [Paragraph("Decisión humana", styles.cell_bold), Paragraph("Hallazgos", styles.cell_bold)],
        *[[Paragraph(a, styles.cell), Paragraph(b, styles.cell)] for a, b in _decision_counts(findings)],
    ]
    side_by_side = Table(
        [[_table(sev_rows, half), _table(dec_rows, half)]],
        colWidths=[doc_w + 3 * mm, doc_w + 3 * mm],
    )
    side_by_side.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))

    cov_rows: list[list[Flowable | str]] = [
        [Paragraph("Cobertura", styles.cell_bold), Paragraph("Valor", styles.cell_bold)],
        *[[Paragraph(_para_text(a), styles.cell), Paragraph(_para_text(b), styles.cell)]
          for a, b in _coverage_rows(summary, data.gaps)],
    ]
    return [
        Paragraph("Resumen ejecutivo", styles.h1),
        Paragraph(f"{SEVERITY_NOTICE}. Total de hallazgos: {len(findings)}.", styles.note),
        Spacer(1, 3),
        side_by_side,
        Spacer(1, 5),
        _table(cov_rows, [118 * mm, 56 * mm]),
        *_data_quality_notes(summary, styles),
    ]


def _finding_block(index: int, finding: JourneyFindingRow, styles: _Styles) -> Flowable:
    title = _para_text(finding.title, TITLE_MAX_CHARS)
    clause = _para_text(finding.clause) if finding.clause and _clean(finding.clause) else "No indicada"
    meta = (
        f"Área: {_label(_DIMENSION_LABELS, finding.dimension)} · Cláusula: {clause} · {_page_text(finding)}<br/>"
        f"{SEVERITY_NOTICE}: {_label(_SEVERITY_LABELS, finding.severity)} · "
        f"Decisión humana: {_label(_DECISION_LABELS, finding.decision)}"
    )
    parts: list[Flowable] = [
        Paragraph(f"{index}. {title}", styles.finding_title),
        Paragraph(meta, styles.meta),
    ]
    quote = _quote_text(finding)
    if quote:
        parts.append(Paragraph(f"«{escape(_truncate(quote, MAIN_QUOTE_MAX_CHARS))}»", styles.quote))
    else:
        parts.append(Paragraph("Cita literal: no disponible (no verificada contra el documento).", styles.note))
    return KeepTogether(parts)


def _main_findings_block(findings: Sequence[JourneyFindingRow], styles: _Styles) -> list[Flowable]:
    items: list[Flowable] = [Paragraph("Hallazgos principales", styles.h1)]
    if not findings:
        items.append(Paragraph("No constan hallazgos registrados para este proyecto.", styles.note))
        return items
    top = order_findings(findings)[:MAX_MAIN_FINDINGS]
    items.append(Paragraph(
        f"Se muestran {len(top)} de {len(findings)} hallazgos, ordenados por severidad propuesta y decisión humana. "
        "El detalle completo figura en el anexo.", styles.note))
    items.extend(_finding_block(i, f, styles) for i, f in enumerate(top, start=1))
    return items


def _score_block(styles: _Styles) -> list[Flowable]:
    """No numbers: the exposure score is not part of the export data."""
    return [
        Paragraph("Puntuación", styles.h1),
        Paragraph(f"<b>Puntuación:</b> {NOT_AVAILABLE_LABEL}", styles.body),
        Paragraph(
            "Este informe no reproduce puntuaciones de coherencia. La puntuación validada y la proyectada se "
            "consultan en el panel del proyecto una vez aprobadas y calibradas.", styles.note),
    ]


def _annex_block(findings: Sequence[JourneyFindingRow], generated_at: datetime, styles: _Styles) -> list[Flowable]:
    items: list[Flowable] = [
        PageBreak(),
        Paragraph("Anexo: detalle de hallazgos", styles.h1),
        Paragraph(f"{SEVERITY_NOTICE}. Se listan todos los hallazgos exportados.", styles.note),
        Spacer(1, 3),
    ]
    if not findings:
        items.append(Paragraph("No constan hallazgos registrados para este proyecto.", styles.note))
        items.append(Paragraph(f"Informe generado el {_format_utc(generated_at)}.", styles.note))
        return items
    heads = ["Nº", "Hallazgo", "Área", "Cláusula", "Pág.", "Severidad propuesta por IA (sin validar)",
             "Decisión humana", "Fecha decisión", "Cita literal"]
    rows: list[list[Flowable | str]] = [[Paragraph(h, styles.cell_bold) for h in heads]]
    for idx, f in enumerate(order_findings(findings), start=1):
        quote = _quote_text(f)
        page = _page_text(f).removeprefix("pág. ")
        rows.append([
            Paragraph(str(idx), styles.cell),
            Paragraph(_para_text(f.title, TITLE_MAX_CHARS), styles.cell),
            Paragraph(_label(_DIMENSION_LABELS, f.dimension), styles.cell),
            Paragraph(_para_text(f.clause) if f.clause and _clean(f.clause) else "No indicada", styles.cell),
            Paragraph(escape(page), styles.cell),
            Paragraph(_label(_SEVERITY_LABELS, f.severity), styles.cell),
            Paragraph(_label(_DECISION_LABELS, f.decision), styles.cell),
            Paragraph(escape(_format_decided_at(f.decided_at)), styles.cell),
            Paragraph(
                f"«{escape(_truncate(quote, ANNEX_QUOTE_MAX_CHARS))}»" if quote
                else f"{_label(_EVIDENCE_LABELS, f.evidence_status)}: sin cita literal",
                styles.cell,
            ),
        ])
    widths = [7, 30, 15, 15, 14, 17, 19, 18, 41]
    scale = (174 * mm) / sum(widths)
    items.append(_table(rows, [w * scale for w in widths]))
    items.append(Spacer(1, 6))
    items.append(Paragraph(f"Informe generado el {_format_utc(generated_at)}.", styles.note))
    return items


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_journey_pdf_bytes(data: JourneyExportData) -> bytes:
    """Render the executive PDF from already-loaded export data (no I/O)."""
    styles = _Styles()
    buffer = io.BytesIO()
    margin = 18 * mm
    doc = BaseDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title="Informe ejecutivo de coherencia contractual",
        author="C2Pro",
        subject="Informe ejecutivo Journey V1",
        lang="es-ES",
    )
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="body")
    doc.addPageTemplates([PageTemplate(id="main", frames=[frame], onPage=_footer(data.summary.project_name))])
    story: list[Flowable] = [
        *_header_block(data.summary, styles),
        *_summary_block(data, styles),
        *_main_findings_block(data.findings, styles),
        *_score_block(styles),
        *_annex_block(data.findings, data.summary.generated_at, styles),
    ]
    doc.build(story)
    return buffer.getvalue()


class BuildJourneyPdfUseCase:
    """Loads the shared export data once and renders the executive PDF from it."""

    def __init__(self, sources: JourneyExportSources) -> None:
        self._sources = sources

    async def execute(self, project_id: UUID, tenant_id: UUID) -> bytes:
        data = await self._sources.load_journey_data(project_id, tenant_id)
        return build_journey_pdf_bytes(data)


__all__ = ["BuildJourneyPdfUseCase", "build_journey_pdf_bytes", "order_findings"]
