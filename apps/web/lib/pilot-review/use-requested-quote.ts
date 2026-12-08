"use client";

import { useMemo } from "react";
import type { EvidenceTarget, RequestedQuote } from "./evidence-link";
import { usePilotFindings } from "./use-pilot-findings";

/** Resolves the quote a link points to (finding id + quote index) from the API data; the URL never carries the text. */
export function useRequestedQuote(projectId: string, target: EvidenceTarget | null): RequestedQuote | null {
  const { report } = usePilotFindings(projectId, { enabled: target !== null });
  return useMemo(() => {
    if (!target || !report) return null;
    const finding = report.findings.find((entry) => entry.id === target.findingId);
    const quote = finding?.quotes[target.quoteIndex] ?? finding?.quotes[0];
    if (!quote) return null;
    return { page: target.page ?? quote.page, text: quote.text };
  }, [report, target]);
}
