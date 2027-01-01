import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { evidenceHref } from "@/lib/pilot-review/evidence-link";
import { pageLabel, quoteStatusLabel, type PilotQuote } from "@/lib/pilot-review/findings";

/** One cited quote: the literal text, its page, how well the server verified it, and a link that opens the PDF on it. */
export function FindingQuote({
  projectId,
  documentId,
  findingId,
  quoteIndex,
  quote,
  testId,
  revisionId,
}: Readonly<{
  projectId: string;
  documentId: string | null;
  findingId: string;
  quoteIndex: number;
  quote: PilotQuote;
  testId?: string;
  revisionId?: string | null;
}>) {
  const notVerified = quote.status === "NOT_VERIFIED";
  return (
    <figure className="space-y-1 border-l-2 pl-3 text-sm" data-testid={testId}>
      <blockquote className="text-muted-foreground">«{quote.text}»</blockquote>
      <figcaption className="flex flex-wrap items-center gap-2 text-xs">
        <span>{pageLabel(quote)}</span>
        <Badge variant={notVerified ? "destructive" : "outline"} className="whitespace-normal">
          {quoteStatusLabel(quote.status)}
        </Badge>
        {documentId ? (
          <Link
            className="font-medium text-primary underline-offset-4 hover:underline"
            href={evidenceHref({ projectId, documentId, page: quote.page, findingId, quoteIndex, revisionId })}
          >
            Ver en el documento
          </Link>
        ) : null}
      </figcaption>
    </figure>
  );
}
