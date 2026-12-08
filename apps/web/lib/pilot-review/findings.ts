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
export type QuoteStatus = "VERIFIED_EXACT" | "VERIFIED_NORMALIZED" | "PAGE_CORRECTED" | "NOT_VERIFIED";
export type ControlStatus = "CUBIERTO" | "CON_RIESGO" | "AUSENTE" | "NO_EVALUADO" | "NO_APLICA";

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
  NO_APLICA: "No aplica",
};

export const AI_PROPOSED_LABEL = "Propuesto por IA · pendiente de confirmar";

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

export interface PilotQuote {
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
  /** True when the finding carries global-review fields (control or type); legacy findings do not. */
  isGlobalReview: boolean;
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

/** The first `limit` findings of CRITICA or ALTA severity, worst first. */
export function topFindings(findings: readonly PilotFinding[], limit = 5): PilotFinding[] {
  return sortFindings(findings)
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
  count: number;
  /** "backend" when the status came from published coverage; "derived" when inferred from the findings. */
  source: "backend" | "derived";
}

/** Backend coverage -> status. Only an explicit CONFORME is "cubierto"; anything unknown fails closed to "no evaluado". */
function coverageStatus(value: string): ControlStatus {
  switch (value) {
    case "CONFORME":
    case "CUBIERTO":
      return "CUBIERTO";
    case "CON_RIESGO":
      return "CON_RIESGO";
    case "AUSENTE":
      return "AUSENTE";
    case "NO_APLICA":
      return "NO_APLICA";
    default:
      // Includes EN_DOCUMENTO_NO_APORTADO: a document that was not provided is not an absent clause.
      return "NO_EVALUADO";
  }
}

/**
 * Status of the 20 EPC controls. Never inferred as covered:
 * - "Con riesgo": a risk/discrepancy finding exists for the control.
 * - "Ausente": only when an absence finding exists for the control.
 * - "Cubierto": only when the backend's published coverage says CONFORME and no finding contradicts it.
 * - "No evaluado": everything else (no finding is not evidence of coverage; a missing document is not an absence).
 */
export function controlStatusTable(
  findings: readonly PilotFinding[],
  coverage?: readonly CoverageInput[] | null,
): ControlRow[] {
  return EPC_CONTROLS.map((control) => {
    const own = findings.filter((finding) => finding.controlId === control.id);
    const published = coverage?.find((entry) => entry.controlId === control.id);
    const fromBackend = published ? coverageStatus(published.status) : null;
    let status: ControlStatus;
    if (own.some((finding) => finding.type === "AUSENCIA")) status = "AUSENTE";
    else if (own.length > 0) status = "CON_RIESGO";
    else if (fromBackend === "CUBIERTO" || fromBackend === "CON_RIESGO" || fromBackend === "NO_APLICA") {
      status = fromBackend;
    } else status = "NO_EVALUADO";
    return {
      controlId: control.id,
      status,
      count: own.length,
      source: published && own.length === 0 ? "backend" : "derived",
    };
  });
}

export const QUOTE_STATUS_LABEL: Record<QuoteStatus, string> = {
  VERIFIED_EXACT: "Cita verificada en el documento",
  VERIFIED_NORMALIZED: "Cita verificada (con pequeños ajustes de formato)",
  PAGE_CORRECTED: "Cita verificada · página corregida",
  NOT_VERIFIED: "Cita no verificada",
};

export function quoteStatusLabel(status: QuoteStatus | null): string {
  return status ? QUOTE_STATUS_LABEL[status] : "Cita encontrada en el texto · página por confirmar";
}

export function pageLabel(quote: PilotQuote): string {
  if (quote.page === null) return "página por confirmar";
  return quote.pageConfirmed ? `pág. ${quote.page}` : `pág. ${quote.page} por confirmar`;
}
