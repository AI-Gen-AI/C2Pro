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
  key: string;
  finding: PilotFinding;
  quoteIndex: number;
  page: number | null;
}

export function DocumentQuotesList({
  projectId,
  documentId,
  findings,
  activeFindingId,
}: Readonly<{ projectId: string; documentId: string; findings: readonly PilotFinding[]; activeFindingId?: string | null }>) {
  const entries: Entry[] = findings.flatMap((finding) =>
    finding.quotes.map((quote, quoteIndex) => ({ key: `${finding.id}-${quoteIndex}`, finding, quoteIndex, page: quote.page })),
  );
  entries.sort((a, b) => (a.page ?? Number.MAX_SAFE_INTEGER) - (b.page ?? Number.MAX_SAFE_INTEGER));
  return (
    <aside aria-label="Citas de este documento" className="space-y-2 rounded-lg border bg-card p-3" data-testid="document-quotes">
      <h2 className="text-sm font-semibold">Citas de este documento ({entries.length})</h2>
      {entries.length === 0 ? (
        <p className="text-sm text-muted-foreground">Este documento no tiene citas asociadas a hallazgos.</p>
      ) : (
        <ul className="max-h-[70vh] space-y-1 overflow-y-auto">
          {entries.map(({ key, finding, quoteIndex, page }) => (
            <li key={key}>
              <Link
                href={evidenceHref({ projectId, documentId, page, findingId: finding.id, quoteIndex, revisionId: finding.revisionId })}
                aria-current={activeFindingId === finding.id ? "true" : undefined}
                className={`block rounded-md border px-2 py-1.5 text-sm hover:bg-muted ${activeFindingId === finding.id ? "border-primary bg-primary/10" : ""}`}
                data-testid={`document-quote-${finding.id}-${quoteIndex}`}
              >
                <span className="flex items-center gap-2">
                  <span className="font-mono text-xs tabular-nums">{page !== null ? `Pág. ${page}` : "Pág. —"}</span>
                  <Badge variant="outline" className={`${gravedadClass(finding.severity)} text-xs`}>
                    {finding.severity ? GRAVEDAD_LABEL[finding.severity] : "Sin evaluar"}
                  </Badge>
                </span>
                <span className="mt-0.5 block line-clamp-2">{finding.title}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}
