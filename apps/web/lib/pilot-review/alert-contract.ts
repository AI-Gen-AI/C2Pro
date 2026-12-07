/**
 * Provisional alerts from the global review (backend work B1, ADR-034) — the contract this screen assumes.
 *
 * Until B1 ships, the generated `AlertResponse` type does not carry these fields; they are read defensively from
 * the response and every absent field simply leaves the alert as an ordinary one:
 *
 *   approval_status: "PENDING" | "APPROVED" | "REJECTED"
 *   severity_status: "PROPOSED_UNVALIDATED"            (already in the generated type)
 *   alert_metadata: {
 *     epc_control_id: "EPC-01".."EPC-20",
 *     finding_type: "RIESGO" | "INCOHERENCIA" | "AUSENCIA",
 *     negotiation_ask: string,
 *     document_id?: string,
 *     quotes: [{ text, page, status: "VERIFIED_EXACT"|"VERIFIED_NORMALIZED"|"PAGE_CORRECTED"|"NOT_VERIFIED",
 *                start?, end?, clause? }]
 *   }
 */
import { normalizeControlId } from "./epc-controls";
import type { FindingType, PilotQuote, QuoteStatus } from "./findings";

export interface ProvisionalAlertSource {
  approval_status?: string | null;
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
}

const STATUSES: readonly QuoteStatus[] = ["VERIFIED_EXACT", "VERIFIED_NORMALIZED", "PAGE_CORRECTED", "NOT_VERIFIED"];

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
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
  return {
    aiProposed: isGlobalReview && provisional,
    controlId,
    findingType,
    ...(ask ? { negotiationAsk: ask } : {}),
    ...(quotes.length > 0 ? { quotes } : {}),
    ...(documentId ? { quoteDocumentId: documentId } : {}),
  };
}
