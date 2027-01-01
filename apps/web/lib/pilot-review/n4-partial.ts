/**
 * Partial (N4) results: the read-only `GET /projects/{id}/documents/{id}/n4-findings` projection of a run that ended
 * incomplete. Nothing here was saved as an alert, so these findings are mapped to register rows for reading only.
 */
import type { PilotFinding, PilotQuote } from "./findings";
import { toGravedad } from "./findings";

export interface N4Finding {
  finding_key: string;
  window_ordinal: number;
  title: string;
  interpretation: string;
  clause_ref: string | null;
  source_quote: string | null;
  n2_quote_status: string;
  original_pdf_quote_status?: string | null;
  page_status?: string | null;
  severity: string;
  severity_proposed?: string | null;
  severity_status?: string | null;
  dimension?: string | null;
  category?: string | null;
  page_start?: number | null;
  page_end?: number | null;
  consequences?: string | null;
  consequence?: string | null;
}

export interface N4Window {
  ordinal: number;
  status: string;
  blocked_reason: string | null;
  blocked_detail?: string | null;
  unresolved_refs: string[];
  has_result: boolean;
}

export interface N4Coverage {
  total: number;
  windows_with_result: number;
  examined: number;
  blocked: number;
  windows: N4Window[];
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Counts only for a server-pinned revision/run with a consistent window inventory; otherwise null (fail closed). */
export function checkedCoverage(data: {
  run_id?: string; document_revision_id?: string; coverage: N4Coverage | null;
} | null): N4Coverage | null {
  const c = data?.coverage;
  if (!c || !UUID.test(data?.run_id ?? "") || !UUID.test(data?.document_revision_id ?? "") ||
    !Number.isSafeInteger(c.total) || c.total <= 0 || !Array.isArray(c.windows) || c.windows.length !== c.total) return null;
  const ordinals = new Set<number>();
  for (const w of c.windows) {
    if (!w || !Number.isSafeInteger(w.ordinal) || w.ordinal < 0 || w.ordinal >= c.total || ordinals.has(w.ordinal) ||
      !["PENDING", "CLAIMED", "FAILED", "BLOCKED", "EXAMINED"].includes(w.status) ||
      typeof w.has_result !== "boolean" || !Array.isArray(w.unresolved_refs) ||
      (w.status === "EXAMINED" && !w.has_result)) return null;
    ordinals.add(w.ordinal);
  }
  return c.examined === c.windows.filter((w) => w.status === "EXAMINED").length &&
    c.blocked === c.windows.filter((w) => w.status === "BLOCKED").length &&
    c.windows_with_result === c.windows.filter((w) => w.has_result).length ? c : null;
}

/** Sections the AI did not (fully) review. Empty when coverage is unknown: the caller says so. */
export function uncoveredWindows(coverage: N4Coverage | null): N4Window[] {
  return coverage?.windows.filter((w) =>
    w.status !== "EXAMINED" || !w.has_result || Boolean(w.blocked_reason || w.unresolved_refs.length > 0)) ?? [];
}

const REASON_ES: Record<string, string> = {
  MODEL_DID_NOT_EXAMINE_WINDOW: "la IA no llegó a examinar esta sección",
  REFERENCES_UNRESOLVED: "referencias a otros documentos sin resolver",
  HUMAN_WAIVED_GAP: "dispensada por una persona; no examinada por la IA",
};

export function windowReasonEs(window: N4Window): string {
  if (window.blocked_reason && REASON_ES[window.blocked_reason]) return REASON_ES[window.blocked_reason];
  if (window.status === "PENDING" || window.status === "CLAIMED") return "análisis pendiente";
  if (window.status === "FAILED") return "el análisis de esta sección falló";
  return "motivo no informado";
}

/** "Sección 3 de 12 (motivo)" for every uncovered section. */
export function uncoveredSectionsEs(coverage: N4Coverage | null): string[] {
  return uncoveredWindows(coverage).map((w) =>
    `Sección ${w.ordinal + 1} de ${coverage?.total} (${windowReasonEs(w)}${
      w.unresolved_refs.length ? `: ${w.unresolved_refs.join("; ")}` : ""})`);
}

function positive(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0 ? value : null;
}

/**
 * One register row per partial finding. The page counts only with the server's `PAGE_LOCATED`; the quote is the
 * literal text found in the analysed text, and it is never reported as checked against the original PDF unless the
 * server says so. The partial projection carries no EPC control, finding type or negotiation ask: those cells stay empty.
 */
export function n4ToFinding(finding: N4Finding, index: number): PilotFinding {
  const exact = finding.n2_quote_status === "N2_EXACT_MATCH" &&
    typeof finding.source_quote === "string" && finding.source_quote.trim().length > 0;
  const page = finding.page_status === "PAGE_LOCATED" ? positive(finding.page_start) : null;
  const pdfVerified = exact && finding.original_pdf_quote_status === "VERIFIED" && page !== null;
  const quotes: PilotQuote[] = exact ? [{
    text: (finding.source_quote as string).trim(),
    page,
    pageConfirmed: pdfVerified,
    clause: finding.clause_ref?.trim() || null,
    status: pdfVerified ? "VERIFIED_EXACT" : "TEXT_MATCH",
    spans: [],
  }] : [];
  const interpretation = (finding.interpretation ?? "").replace(/\s+/g, " ").trim();
  const consequence = (finding.consequences ?? finding.consequence ?? "").trim();
  const description = [
    interpretation,
    consequence ? `Consecuencias (estimación de la IA): ${consequence}` : "",
    finding.clause_ref?.trim() ? `Referencia contractual: ${finding.clause_ref.trim()}` : "",
    exact ? "" : "No se localizó una cita literal en el texto analizado.",
  ].filter(Boolean).join("\n");
  return {
    id: finding.finding_key,
    ordinal: index,
    title: finding.title,
    summary: interpretation.split(/(?<=\.)\s/)[0] ?? "",
    description,
    severity: finding.severity_status === "PROPOSED_UNVALIDATED" ? toGravedad(finding.severity_proposed) : null,
    type: null,
    controlId: null,
    ask: null,
    quotes,
    decision: null,
    isGlobalReview: false,
    raw: null,
  };
}
