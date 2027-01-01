/**
 * Pilot review surface: the global-review findings as a buyer reads them.
 *
 * The backend publishes each finding as a free-form `risk` dictionary (see the HITL findings read model). This
 * module normalises that dictionary once, so every screen (Resumen, Revisión, Alertas, Evidencia) sorts, groups,
 * counts and labels findings the same way. Nothing here validates or confirms anything: severity is always the
 * AI proposal, a quote status is whatever the server verification said, and a missing field stays missing.
 */
import type { ReviewFindingResponse } from "@/lib/api/generated/models";
import { EPC_CONTROLS, normalizeControlId } from "./epc-controls";

export type Gravedad = "CRITICA" | "ALTA" | "MEDIA" | "BAJA";
export type FindingType = "RIESGO" | "INCOHERENCIA" | "AUSENCIA";
export type QuoteStatus =
  | "VERIFIED_EXACT" | "VERIFIED_NORMALIZED" | "PAGE_CORRECTED" | "NOT_VERIFIED"
  /** Partial (N4) results only: found in the analysed text, never checked against the original PDF. */
  | "TEXT_MATCH";
export type ControlStatus = "CUBIERTO" | "CON_RIESGO" | "AUSENTE" | "NO_EVALUADO";

export const GRAVEDADES: readonly Gravedad[] = ["CRITICA", "ALTA", "MEDIA", "BAJA"];

export const GRAVEDAD_LABEL: Record<Gravedad, string> = {
  CRITICA: "Crítica",
  ALTA: "Alta",
  MEDIA: "Media",
  BAJA: "Baja",
};

export const FINDING_TYPE_LABEL: Record<FindingType, string> = {
  RIESGO: "Riesgo",
  INCOHERENCIA: "Discrepancia",
  AUSENCIA: "Ausencia",
};

export const CONTROL_STATUS_LABEL: Record<ControlStatus, string> = {
  CUBIERTO: "Cubierto",
  CON_RIESGO: "Con riesgo",
  AUSENTE: "Ausente",
  NO_EVALUADO: "No evaluado",
};

export const AI_PROPOSED_LABEL = "Propuesto por IA · pendiente de confirmar";

/** ADR-034 Enmienda 1: the status a non-gated finding carries once C2Pro accepted it without a human. */
export const AUTO_ACCEPTED_LABEL = "Aceptado por C2Pro";
/** The notice every pilot screen shows (Resumen, Alertas, Revisión, Evidencia) and the report's note repeats. */
export const AI_ERRORS_NOTICE = "C2Pro usa IA y puede cometer errores: comprueba las citas antes de decidir.";
/** Label Coherence/Health results must carry while they include findings nobody confirmed. */
export const INCLUDES_AUTO_ACCEPTED_LABEL = "incluye hallazgos aceptados por C2Pro";

export type AcceptanceSource = "AUTO_C2PRO" | "HUMAN";

const SEVERITY_ALIASES: Record<string, Gravedad> = {
  CRITICA: "CRITICA", CRÍTICA: "CRITICA", CRITICAL: "CRITICA",
  ALTA: "ALTA", HIGH: "ALTA",
  MEDIA: "MEDIA", MEDIUM: "MEDIA",
  BAJA: "BAJA", LOW: "BAJA",
};

const SEVERITY_RANK: Record<Gravedad, number> = { CRITICA: 4, ALTA: 3, MEDIA: 2, BAJA: 1 };

export function toGravedad(value: unknown): Gravedad | null {
  return typeof value === "string" ? SEVERITY_ALIASES[value.trim().toUpperCase()] ?? null : null;
}

export function severityRank(value: Gravedad | null): number {
  return value ? SEVERITY_RANK[value] : 0;
}

export interface QuoteSpan {
  page: number;
  start: number;
  end: number;
}

/** A highlight rectangle on a page, normalised 0-1 from the top-left corner (optional `quotes[].boxes` API field). */
export interface QuoteBox { page: number; x0: number; y0: number; x1: number; y1: number }

export interface PilotQuote {
  /** OCR word boxes (backend work pending): drawn over the page when present. */
  boxes?: QuoteBox[];
  text: string;
  /** Verified (physical) page, or the unverified claim when the server could not confirm it; null when unknown. */
  page: number | null;
  /** True only when the server located the quote and so confirmed the page. */
  pageConfirmed: boolean;
  clause: string | null;
  status: QuoteStatus | null;
  spans: QuoteSpan[];
}

export interface PilotFinding {
  id: string;
  ordinal: number;
  title: string;
  /** One line: the first sentence of the analysis. */
  summary: string;
  description: string;
  severity: Gravedad | null;
  type: FindingType | null;
  controlId: string | null;
  /** "Qué pedir": the concrete negotiation ask. */
  ask: string | null;
  quotes: PilotQuote[];
  decision: string | null;
  /** Who accepted a CONFIRMED finding: C2Pro automatically or a person. Null when undecided, dismissed or unknown. */
  acceptanceSource?: AcceptanceSource | null;
  /** True when the finding carries global-review fields (control or type); legacy findings do not. */
  isGlobalReview: boolean;
  /** Document revision the finding belongs to (B1 alerts); null for legacy findings. */
  documentId?: string | null;
  revisionId?: string | null;
  /** The server's finding row (legacy review path); null for findings read from B1 alerts. */
  raw: ReviewFindingResponse | null;
}

function text(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function positivePage(value: unknown): number | null {
  const page = typeof value === "string" && /^\d+$/.test(value.trim()) ? Number(value) : value;
  return typeof page === "number" && Number.isSafeInteger(page) && page > 0 ? page : null;
}

function quoteStatus(value: unknown): QuoteStatus | null {
  return value === "VERIFIED_EXACT" || value === "VERIFIED_NORMALIZED" || value === "PAGE_CORRECTED" ||
    value === "NOT_VERIFIED"
    ? value
    : null;
}

function spansOf(value: unknown): QuoteSpan[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((entry): QuoteSpan[] => {
    if (!entry || typeof entry !== "object") return [];
    const span = entry as Record<string, unknown>;
    const page = positivePage(span.page);
    const start = typeof span.start === "number" ? span.start : null;
    const end = typeof span.end === "number" ? span.end : null;
    return page !== null && start !== null && end !== null && start >= 0 && end > start ? [{ page, start, end }] : [];
  });
}

function quotesOf(risk: Record<string, unknown>): PilotQuote[] {
  const citations = Array.isArray(risk.verification_citations) ? risk.verification_citations : [];
  const fromCitations = citations.flatMap((entry): PilotQuote[] => {
    if (!entry || typeof entry !== "object") return [];
    const citation = entry as Record<string, unknown>;
    const quote = text(citation.text);
    if (!quote) return [];
    const status = quoteStatus(citation.status);
    const actual = positivePage(citation.actual_page);
    const claimed = positivePage(citation.claimed_page);
    return [{
      text: quote,
      page: status === "NOT_VERIFIED" ? claimed : actual ?? claimed,
      pageConfirmed: status !== "NOT_VERIFIED" && status !== null && actual !== null,
      clause: text(citation.clause),
      status,
      spans: spansOf(citation.original_spans),
    }];
  });
  if (fromCitations.length > 0) return fromCitations;

  const literals = [risk.source_quote, ...(Array.isArray(risk.supporting_quotes) ? risk.supporting_quotes : [])]
    .map(text)
    .filter((value): value is string => value !== null);
  const page = positivePage(risk.page_number);
  return literals.map((literal, index) => ({
    text: literal,
    page: index === 0 ? page : null,
    pageConfirmed: false,
    clause: index === 0 ? text(risk.clause_ref) : null,
    status: null,
    spans: [],
  }));
}

function firstSentence(value: string): string {
  const normalized = value.replace(/\s+/g, " ").trim();
  const sentence = normalized.match(/^.{5,}?[.!?](?=\s|$)/)?.[0];
  if (sentence && sentence.length <= 220) return sentence;
  if (normalized.length <= 220) return normalized;
  const cut = normalized.slice(0, 220);
  return `${cut.slice(0, Math.max(100, cut.lastIndexOf(" "))).trimEnd()}…`;
}

export function normalizeFinding(finding: ReviewFindingResponse): PilotFinding {
  const risk = (finding.risk ?? {}) as Record<string, unknown>;
  const description = text(risk.description) ?? text(risk.risk_reason) ?? "";
  const type = risk.finding_type === "RIESGO" || risk.finding_type === "INCOHERENCIA" || risk.finding_type === "AUSENCIA"
    ? risk.finding_type
    : null;
  const controlId = normalizeControlId(risk.epc_control_id);
  return {
    id: finding.finding_id,
    ordinal: finding.ordinal,
    title: text(risk.title) ?? `Hallazgo ${finding.ordinal + 1}`,
    summary: description ? firstSentence(description) : "",
    description,
    severity: toGravedad(risk.severity_status === undefined || risk.severity_status === "PROPOSED_UNVALIDATED"
      ? risk.severity_proposed ?? risk.severity
      : null),
    type,
    controlId,
    ask: text(risk.negotiation_ask),
    quotes: quotesOf(risk),
    decision: finding.current?.action ?? null,
    isGlobalReview: type !== null || controlId !== null || text(risk.negotiation_ask) !== null,
    raw: finding,
  };
}

/** Severity (worst first), then control (EPC-01 first, none last), then the model's own order. */
export function compareFindings(a: PilotFinding, b: PilotFinding): number {
  return severityRank(b.severity) - severityRank(a.severity) ||
    controlOrder(a.controlId) - controlOrder(b.controlId) ||
    a.ordinal - b.ordinal;
}

function controlOrder(id: string | null): number {
  const index = EPC_CONTROLS.findIndex((control) => control.id === id);
  return index === -1 ? EPC_CONTROLS.length : index;
}

export function sortFindings(findings: readonly PilotFinding[]): PilotFinding[] {
  return [...findings].sort(compareFindings);
}

export interface ControlGroup {
  controlId: string | null;
  worst: Gravedad | null;
  findings: PilotFinding[];
}

/** Groups by EPC control. Groups are ordered by their worst severity, then control; findings inside by severity. */
export function groupByControl(findings: readonly PilotFinding[]): ControlGroup[] {
  const groups = new Map<string | null, PilotFinding[]>();
  for (const finding of sortFindings(findings)) {
    const list = groups.get(finding.controlId) ?? [];
    list.push(finding);
    groups.set(finding.controlId, list);
  }
  return [...groups.entries()]
    .map(([controlId, list]) => ({ controlId, worst: list[0].severity, findings: list }))
    .sort((a, b) =>
      severityRank(b.worst) - severityRank(a.worst) || controlOrder(a.controlId) - controlOrder(b.controlId));
}

export type SeverityCounts = Record<Gravedad | "SIN_EVALUAR", number>;

export function countBySeverity(findings: readonly PilotFinding[]): SeverityCounts {
  const counts: SeverityCounts = { CRITICA: 0, ALTA: 0, MEDIA: 0, BAJA: 0, SIN_EVALUAR: 0 };
  for (const finding of findings) counts[finding.severity ?? "SIN_EVALUAR"] += 1;
  return counts;
}

/**
 * The first `limit` findings of CRITICA or ALTA severity: severity, then EPC control, then ordinal. Findings the
 * buyer dismissed ("No procede") are excluded.
 */
export function topFindings(findings: readonly PilotFinding[], limit = 5): PilotFinding[] {
  return sortFindings(findings)
    .filter((finding) => finding.decision !== "REJECTED" && finding.decision !== "DISMISSED")
    .filter((finding) => finding.severity === "CRITICA" || finding.severity === "ALTA")
    .slice(0, limit);
}

/**
 * Whether the finding is queued for the buyer's decision (ADR-034): CRITICA, a discrepancy, or any quote the
 * server could not verify. A finding that already carries a decision no longer needs one.
 */
export function needsDecision(finding: PilotFinding): boolean {
  if (finding.decision) return false;
  return finding.severity === "CRITICA" || finding.type === "INCOHERENCIA" ||
    finding.quotes.some((quote) => quote.status === "NOT_VERIFIED");
}

export interface CoverageInput {
  controlId: string;
  status: string;
}

export interface ControlRow {
  controlId: string;
  status: ControlStatus;
  /** Number of findings listed for the control. Display only: it never changes the status. */
  count: number;
}

const PUBLISHED_STATUS: Record<string, ControlStatus> = {
  CON_RIESGO: "CON_RIESGO",
  AUSENTE: "AUSENTE",
  CUBIERTO: "CUBIERTO",
  NO_EVALUADO: "NO_EVALUADO",
};

/**
 * Status of the 20 EPC controls. The backend's published `control_coverage` is the ONLY authority (ADR-034):
 * the four published values map one to one, and nothing is recomputed from the findings. A control that is missing
 * from the published rows, carries an unknown value, or appears more than once is "No evaluado" (fail closed).
 * An explicit AUSENTE stays "Ausente" even when no finding is listed for it.
 */
export function controlStatusTable(
  findings: readonly PilotFinding[],
  coverage?: readonly CoverageInput[] | null,
): ControlRow[] {
  const published = new Map<string, string[]>();
  for (const entry of coverage ?? []) {
    const id = normalizeControlId(entry.controlId) ?? entry.controlId;
    published.set(id, [...(published.get(id) ?? []), entry.status]);
  }
  return EPC_CONTROLS.map((control) => {
    const rows = published.get(control.id) ?? [];
    const status = rows.length === 1 ? (PUBLISHED_STATUS[rows[0]] ?? "NO_EVALUADO") : "NO_EVALUADO";
    return {
      controlId: control.id,
      status,
      count: findings.filter((finding) => finding.controlId === control.id).length,
    };
  });
}

export const QUOTE_STATUS_LABEL: Record<QuoteStatus, string> = {
  VERIFIED_EXACT: "Cita localizada en el documento",
  VERIFIED_NORMALIZED: "Cita localizada (formato normalizado)",
  PAGE_CORRECTED: "Cita localizada · página corregida",
  NOT_VERIFIED: "Cita no verificada",
  TEXT_MATCH: "Cita encontrada en el texto · página por confirmar",
};

export function quoteStatusLabel(status: QuoteStatus | null): string {
  return status ? QUOTE_STATUS_LABEL[status] : "Estado de verificación no disponible · página por confirmar si procede";
}

export function pageLabel(quote: PilotQuote): string {
  if (quote.page === null) return "página por confirmar";
  return quote.pageConfirmed ? `pág. ${quote.page}` : `pág. ${quote.page} por confirmar`;
}
