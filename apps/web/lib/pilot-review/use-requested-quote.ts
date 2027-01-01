"use client";

import { useMemo } from "react";
import type { EvidenceTarget, RequestedQuote } from "./evidence-link";
import type { PilotReport } from "./use-pilot-findings";
import { usePilotFindings } from "./use-pilot-findings";

export interface RequestedQuoteState {
  quote: RequestedQuote | null;
  /** True once the data answered and the link's quote cannot be resolved for this document revision. */
  unavailable: boolean;
}

export const QUOTE_UNAVAILABLE_MESSAGE = "Cita no disponible para esta versión del documento";

/**
 * Resolves the quote a link points to against the report of the SAME document revision. Strict by design: a finding
 * that is not in that revision, a quote index that does not exist, or a revision/document that differs from the
 * link's all yield "unavailable". There is no fallback to the first quote and the link's page never overrides the
 * quote's own page.
 */
export function resolveRequestedQuote(report: PilotReport | null, target: EvidenceTarget): RequestedQuoteState {
  const unavailable: RequestedQuoteState = { quote: null, unavailable: true };
  if (!report) return unavailable;
  const finding = report.findings.find((entry) => entry.id === target.findingId);
  if (!finding) return unavailable;
  if (finding.revisionId) {
    // B1 finding: the link must name the same revision as the finding and as the analysis shown.
    if (!target.revisionId || target.revisionId !== finding.revisionId) return unavailable;
    if (report.revisionId && report.revisionId !== finding.revisionId) return unavailable;
    if (finding.documentId && target.documentId && finding.documentId !== target.documentId) return unavailable;
  }
  const quote = finding.quotes[target.quoteIndex];
  if (!quote) return unavailable;
  return {
    quote: { page: quote.page, text: quote.text, status: quote.status, ...(quote.boxes?.length ? { boxes: quote.boxes } : {}) },
    unavailable: false,
  };
}

/** Resolves the quote a link points to (finding id + quote index + revision) from the API data; the URL never carries the text. */
export function useRequestedQuote(projectId: string, target: EvidenceTarget | null): RequestedQuoteState {
  const { report, isLoading } = usePilotFindings(projectId, { enabled: target !== null, documentId: target?.documentId ?? null });
  return useMemo(() => {
    if (!target || isLoading) return { quote: null, unavailable: false };
    return resolveRequestedQuote(report, target);
  }, [report, isLoading, target]);
}
