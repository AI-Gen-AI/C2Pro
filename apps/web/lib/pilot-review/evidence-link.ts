import type { QuoteBox, QuoteStatus } from "./findings";

/**
 * Link from a finding or an alert to the source PDF: the page it was found on and which quote to highlight.
 *
 * No contract text travels in the URL (browser history, referrers and request logs would keep it). The link carries
 * only identifiers: the document, the page, the finding (or alert) id and the index of the quote inside it. The
 * evidence screen resolves the quote text from the API (see `useRequestedQuote`).
 */
export interface EvidenceLinkInput {
  projectId: string;
  documentId?: string | null;
  page?: number | null;
  /** Finding id (review findings) or alert id (B1 alerts) that owns the quote. */
  findingId?: string | null;
  /** Index of the quote inside that finding or alert. */
  quoteIndex?: number | null;
  /** Document revision the finding was raised on (B1). Sent as `findingRevision`: it is NOT the pinned-PDF `revisionId`. */
  revisionId?: string | null;
  returnReviewItemId?: string | null;
}

export function evidenceHref(input: EvidenceLinkInput): string {
  const query = new URLSearchParams();
  if (input.documentId) query.set("documentId", input.documentId);
  if (typeof input.page === "number" && Number.isSafeInteger(input.page) && input.page >= 1) {
    query.set("page", String(input.page));
  }
  if (input.findingId) {
    query.set("finding", input.findingId);
    if (typeof input.quoteIndex === "number" && Number.isSafeInteger(input.quoteIndex) && input.quoteIndex >= 0) {
      query.set("q", String(input.quoteIndex));
    }
    if (input.revisionId) query.set("findingRevision", input.revisionId);
  }
  if (input.returnReviewItemId) query.set("returnReviewItemId", input.returnReviewItemId);
  const suffix = query.toString();
  return `/projects/${encodeURIComponent(input.projectId)}/evidence${suffix ? `?${suffix}` : ""}`;
}

export interface EvidenceTarget {
  page: number | null;
  findingId: string;
  quoteIndex: number;
  /** Revision the link says the finding belongs to; null for legacy links. */
  revisionId: string | null;
  /** Document the link points to; null when absent. */
  documentId: string | null;
}

/** Reads which finding quote a link asks the viewer to highlight; no finding id -> null. */
export function readEvidenceTarget(params: { get(name: string): string | null }): EvidenceTarget | null {
  const findingId = params.get("finding")?.trim();
  if (!findingId) return null;
  const rawPage = params.get("page");
  const page = rawPage && /^\d+$/.test(rawPage) && Number(rawPage) >= 1 ? Number(rawPage) : null;
  const rawIndex = params.get("q");
  // Absent -> the first quote; present but malformed -> -1, which never resolves (no silent fallback).
  const quoteIndex = rawIndex === null ? 0 : /^\d+$/.test(rawIndex) ? Number(rawIndex) : -1;
  const revisionId = params.get("findingRevision")?.trim() || null;
  const documentId = params.get("documentId")?.trim() || null;
  return { page, findingId, quoteIndex, revisionId, documentId };
}

export interface RequestedQuote {
  page: number | null;
  text: string;
  /** Verification status of the quote, shown when the page has no text layer (scanned contract). */
  status?: QuoteStatus | null;
  /** Optional normalised rectangles (0-1) to draw over the page. */
  boxes?: QuoteBox[];
}
