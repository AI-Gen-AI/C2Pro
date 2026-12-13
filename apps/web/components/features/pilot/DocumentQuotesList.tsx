"use client";

/**
 * "Citas de este documento": every literal quote the findings rest on, by page, so the buyer can check each one in the
 * original contract. A click opens the PDF on that page with the quote highlighted (ids-only deep link).
 */
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { evidenceHref } from "@/lib/pilot-review/evidence-link";
import { GRAVEDAD_LABEL, type PilotFinding } from "@/lib/pilot-review/findings";
import { gravedadClass } from "./pilot-ui";

interface Entry {
  finding: PilotFinding;
  /** Distinct pages of the finding's quotes, ascending; quotes without a page are not listed here. */
  pages: number[];
}

const pageLabel = (pages: readonly number[]) => (pages.length > 0 ? `Pág. ${pages.join(", ")}` : "Pág. —");

export function DocumentQuotesList({
  projectId,
  documentId,
  findings,
  activeFindingId,
}: Readonly<{ projectId: string; documentId: string; findings: readonly PilotFinding[]; activeFindingId?: string | null }>) {
  // One row per finding: the same finding quoted on several pages is one row with its page list, not duplicates.
  const entries: Entry[] = findings
    .filter((finding) => finding.quotes.length > 0)
    .map((finding) => ({
      finding,
      pages: [...new Set(finding.quotes.flatMap((quote) => (quote.page !== null ? [quote.page] : [])))].sort((a, b) => a - b),
    }));
  entries.sort((a, b) => (a.pages[0] ?? Number.MAX_SAFE_INTEGER) - (b.pages[0] ?? Number.MAX_SAFE_INTEGER));
  const quoteCount = entries.reduce((sum, { finding }) => sum + finding.quotes.length, 0);
  const hrefOf = (finding: PilotFinding, quoteIndex: number) =>
    evidenceHref({ projectId, documentId, page: finding.quotes[quoteIndex].page, findingId: finding.id, quoteIndex, revisionId: finding.revisionId });
  return (
    <aside aria-label="Citas de este documento" className="space-y-2 rounded-lg border bg-card p-3" data-testid="document-quotes">
      <h2 className="text-sm font-semibold">Citas de este documento ({quoteCount})</h2>
      {entries.length === 0 ? (
        <p className="text-sm text-muted-foreground">Este documento no tiene citas asociadas a hallazgos.</p>
      ) : (
        <ul className="max-h-[70vh] space-y-1 overflow-y-auto">
          {entries.map(({ finding, pages }) => {
            const active = activeFindingId === finding.id;
            return (
              <li key={finding.id} className={`rounded-md border text-sm ${active ? "border-primary bg-primary/10" : ""}`}>
                <Link
                  href={hrefOf(finding, 0)}
                  aria-current={active ? "true" : undefined}
                  className="block rounded-md px-2 py-1.5 hover:bg-muted"
                  data-testid={`document-finding-${finding.id}`}
                >
                  <span className="flex items-center gap-2">
                    <span className="font-mono text-xs tabular-nums">{pageLabel(pages)}</span>
                    <Badge variant="outline" className={`${gravedadClass(finding.severity)} text-xs`}>
                      {finding.severity ? GRAVEDAD_LABEL[finding.severity] : "Sin evaluar"}
                    </Badge>
                  </span>
                  <span className="mt-0.5 block line-clamp-2">{finding.title}</span>
                </Link>
                {finding.quotes.length > 1 ? (
                  <ul className="flex flex-wrap gap-1 px-2 pb-1.5" aria-label={`Citas de: ${finding.title}`}>
                    {finding.quotes.map((quote, quoteIndex) => (
                      <li key={`${finding.id}-${quoteIndex}`}>
                        <Link
                          href={hrefOf(finding, quoteIndex)}
                          className="rounded border px-1.5 py-0.5 text-xs hover:bg-muted"
                          data-testid={`document-quote-${finding.id}-${quoteIndex}`}
                        >
                          Cita {quoteIndex + 1} · {quote.page !== null ? `pág. ${quote.page}` : "pág. —"}
                        </Link>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </aside>
  );
}
