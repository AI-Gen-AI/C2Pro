/**
 * Link from a finding or an alert to the source PDF: the page it was found on and the quote to highlight.
 * The quote travels as text in the URL (clipped), so the viewer can find it in the page text layer.
 */
const MAX_QUOTE_IN_URL = 400;

export interface EvidenceLinkInput {
  projectId: string;
  documentId?: string | null;
  page?: number | null;
  quote?: string | null;
  returnReviewItemId?: string | null;
}

export function evidenceHref(input: EvidenceLinkInput): string {
  const query = new URLSearchParams();
  if (input.documentId) query.set("documentId", input.documentId);
  if (typeof input.page === "number" && Number.isSafeInteger(input.page) && input.page >= 1) {
    query.set("page", String(input.page));
  }
  const quote = input.quote?.replace(/\s+/g, " ").trim();
  if (quote) query.set("quote", quote.length > MAX_QUOTE_IN_URL ? quote.slice(0, MAX_QUOTE_IN_URL) : quote);
  if (input.returnReviewItemId) query.set("returnReviewItemId", input.returnReviewItemId);
  const suffix = query.toString();
  return `/projects/${encodeURIComponent(input.projectId)}/evidence${suffix ? `?${suffix}` : ""}`;
}

export interface RequestedQuote {
  page: number | null;
  text: string;
}

/** Reads the quote a link asks the viewer to highlight; absent or empty -> null. */
export function readRequestedQuote(params: { get(name: string): string | null }): RequestedQuote | null {
  const text = params.get("quote")?.replace(/\s+/g, " ").trim() ?? "";
  if (!text) return null;
  const rawPage = params.get("page");
  const page = rawPage && /^\d+$/.test(rawPage) && Number(rawPage) >= 1 ? Number(rawPage) : null;
  return { page, text };
}
