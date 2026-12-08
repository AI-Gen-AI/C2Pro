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
  }
  if (input.returnReviewItemId) query.set("returnReviewItemId", input.returnReviewItemId);
  const suffix = query.toString();
  return `/projects/${encodeURIComponent(input.projectId)}/evidence${suffix ? `?${suffix}` : ""}`;
}

export interface EvidenceTarget {
  page: number | null;
  findingId: string;
  quoteIndex: number;
}

/** Reads which finding quote a link asks the viewer to highlight; no finding id -> null. */
export function readEvidenceTarget(params: { get(name: string): string | null }): EvidenceTarget | null {
  const findingId = params.get("finding")?.trim();
  if (!findingId) return null;
  const rawPage = params.get("page");
  const page = rawPage && /^\d+$/.test(rawPage) && Number(rawPage) >= 1 ? Number(rawPage) : null;
  const rawIndex = params.get("q");
  const quoteIndex = rawIndex && /^\d+$/.test(rawIndex) ? Number(rawIndex) : 0;
  return { page, findingId, quoteIndex };
}

export interface RequestedQuote {
  page: number | null;
  text: string;
}
