/**
 * Provisional alerts from the global review (backend work B1, ADR-034, PR #1382).
 *
 * The generated `AlertResponse` / `AlertListResponse` types do not carry these fields yet (the client is not
 * regenerated in this PR), so they are typed locally here and read defensively: every absent field simply leaves the
 * alert as an ordinary one:
 *
 *   approval_status: "PENDING" | "APPROVED" | "REJECTED"
 *   severity_status: "PROPOSED_UNVALIDATED"            (already in the generated type)
 *   alert_metadata: {
 *     epc_control_id: "EPC-01".."EPC-20",
 *     finding_type: "RIESGO" | "INCOHERENCIA" | "AUSENCIA",
 *     negotiation_ask: string,
 *     document_id?: string, document_revision_id?: string,
 *     quotes: [{ text, page, status: "VERIFIED_EXACT"|"VERIFIED_NORMALIZED"|"PAGE_CORRECTED"|"NOT_VERIFIED",
 *                start?, end?, clause? }],
 *     severity_proposed: "critical"|"high"|"medium"|"low",   (or the top-level `severity_proposed`)
 *     severity_status: "PROPOSED_UNVALIDATED",
 *     finding_hash: string,
 *     description?: string, document_filename?: string
 *   }
 * The list response carries `selective_reviews: [{ document_id, document_revision_id, finding_count,
 * control_coverage: [{ epc_control_id, status: "CON_RIESGO"|"AUSENTE"|"CUBIERTO"|"NO_EVALUADO" }] }]` (20 rows each).
 * `control_coverage` is the only authority for the control table.
 */
import { normalizeControlId } from "./epc-controls";
import { toGravedad, type FindingType, type PilotFinding, type PilotQuote, type QuoteBox, type QuoteStatus } from "./findings";

export interface ProvisionalAlertSource {
  approval_status?: string | null;
  acceptance_source?: string | null;
  severity_status?: string | null;
  alert_metadata?: Record<string, unknown> | null;
  finding_source?: { review_document_id?: string | null } | null;
  detection_evidence?: { source_document_id?: string | null } | null;
}

export interface ProvisionalAlertFields {
  aiProposed: boolean;
  controlId: string | null;
  findingType: FindingType | null;
  negotiationAsk?: string;
  quotes?: PilotQuote[];
  quoteDocumentId?: string;
  documentRevisionId?: string;
}

const STATUSES: readonly QuoteStatus[] = ["VERIFIED_EXACT", "VERIFIED_NORMALIZED", "PAGE_CORRECTED", "NOT_VERIFIED"];

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function boxesOf(raw: unknown): QuoteBox[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((entry): QuoteBox[] => {
    if (!entry || typeof entry !== "object") return [];
    const box = entry as Record<string, unknown>;
    const { page, x0, y0, x1, y1 } = box;
    const unit = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= 1;
    if (typeof page !== "number" || !Number.isSafeInteger(page) || page < 1) return [];
    if (!unit(x0) || !unit(y0) || !unit(x1) || !unit(y1) || x1 <= x0 || y1 <= y0) return [];
    return [{ page, x0, y0, x1, y1 }];
  });
}

function quotesOf(metadata: Record<string, unknown>): PilotQuote[] {
  const raw = Array.isArray(metadata.quotes) ? metadata.quotes : [];
  return raw.flatMap((entry): PilotQuote[] => {
    if (!entry || typeof entry !== "object") return [];
    const record = entry as Record<string, unknown>;
    const quote = text(record.text);
    if (!quote) return [];
    const status = STATUSES.find((value) => value === record.status) ?? null;
    const page = typeof record.page === "number" && Number.isSafeInteger(record.page) && record.page >= 1
      ? record.page
      : null;
    const start = typeof record.start === "number" ? record.start : null;
    const end = typeof record.end === "number" ? record.end : null;
    return [{
      boxes: boxesOf(record.boxes),
      text: quote,
      page,
      pageConfirmed: status !== null && status !== "NOT_VERIFIED" && page !== null,
      clause: text(record.clause),
      status,
      spans: page !== null && start !== null && end !== null && start >= 0 && end > start
        ? [{ page, start, end }]
        : [],
    }];
  });
}

export function provisionalAlertFields(alert: ProvisionalAlertSource): ProvisionalAlertFields {
  const metadata = alert.alert_metadata ?? {};
  const controlId = normalizeControlId(metadata.epc_control_id);
  const type = metadata.finding_type;
  const findingType = type === "RIESGO" || type === "INCOHERENCIA" || type === "AUSENCIA" ? type : null;
  const isGlobalReview = controlId !== null || findingType !== null;
  const provisional = alert.approval_status === "PENDING" || alert.severity_status === "PROPOSED_UNVALIDATED";
  const quotes = quotesOf(metadata);
  const ask = text(metadata.negotiation_ask);
  const documentId = text(metadata.document_id) ?? alert.finding_source?.review_document_id ??
    alert.detection_evidence?.source_document_id ?? null;
  const revisionId = text(metadata.document_revision_id);
  return {
    aiProposed: isGlobalReview && provisional,
    ...(revisionId ? { documentRevisionId: revisionId } : {}),
    controlId,
    findingType,
    ...(ask ? { negotiationAsk: ask } : {}),
    ...(quotes.length > 0 ? { quotes } : {}),
    ...(documentId ? { quoteDocumentId: documentId } : {}),
  };
}

export interface B1AlertRow extends ProvisionalAlertSource {
  id: string;
  message?: string | null;
  created_at?: string | null;
  severity?: string | null;
  severity_proposed?: string | null;
}

/** Whether an alert row is a global-review alert of the B1 contract (carries control or finding type). */
export function isGlobalReviewAlert(alert: ProvisionalAlertSource): boolean {
  const fields = provisionalAlertFields(alert);
  return fields.controlId !== null || fields.findingType !== null;
}

/**
 * A global-review alert as a finding for the Resumen. Only B1 alerts qualify: ordinary rule alerts are not part of
 * the contract review report. The decision comes from `approval_status` (APPROVED -> confirmed, REJECTED -> rejected).
 */
export function alertToFinding(alert: B1AlertRow, ordinal: number): PilotFinding | null {
  if (!isGlobalReviewAlert(alert)) return null;
  const metadata = alert.alert_metadata ?? {};
  const fields = provisionalAlertFields(alert);
  const proposed = alert.severity_status === "ASSESSED"
    ? alert.severity
    : metadata.severity_proposed ?? alert.severity_proposed;
  const description = text(metadata.description) ?? "";
  const decision = alert.approval_status === "APPROVED"
    ? "CONFIRMED"
    : alert.approval_status === "REJECTED" ? "REJECTED" : null;
  return {
    id: alert.id,
    ordinal,
    title: text(alert.message) ?? `Hallazgo ${ordinal + 1}`,
    summary: description.split(/(?<=[.!?])\s/)[0]?.slice(0, 220) ?? "",
    description,
    severity: toGravedad(proposed),
    type: fields.findingType,
    controlId: fields.controlId,
    ask: fields.negotiationAsk ?? null,
    quotes: fields.quotes ?? [],
    decision,
    acceptanceSource: decision === "CONFIRMED" && (alert.acceptance_source === "AUTO_C2PRO" || alert.acceptance_source === "HUMAN")
      ? alert.acceptance_source
      : null,
    isGlobalReview: true,
    documentId: fields.quoteDocumentId ?? null,
    revisionId: fields.documentRevisionId ?? null,
    raw: null,
  };
}
