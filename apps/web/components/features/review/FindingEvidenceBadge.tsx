import { Badge } from "@/components/ui/badge";

type EvidenceInput = {
  exact: boolean;
  pdfStatus?: unknown;
  pageStatus?: unknown;
  page?: unknown;
  pageEnd?: unknown;
  locator?: unknown;
};

function pageNumber(value: unknown): number | null {
  const page = typeof value === "string" && /^\d+$/.test(value.trim()) ? Number(value) : value;
  return typeof page === "number" && Number.isSafeInteger(page) && page > 0 ? page : null;
}

/**
 * Fail closed: only the server projection's explicit `original_pdf_quote_status === "VERIFIED"`
 * supports a claim about the original PDF, and only the server's positive `PAGE_LOCATED` supports
 * any page number. A missing, unknown or legacy value is UNVERIFIED. PAGE_LOCATED alone (#1339)
 * locates a suggested page; it never verifies the quote against the PDF.
 */
export function evidenceLabel(input: EvidenceInput) {
  const pageLocated = input.pageStatus === "PAGE_LOCATED";
  const start = pageLocated ? pageNumber(input.page) : null;
  const end = start === null ? null : pageNumber(input.pageEnd);
  const page = start === null ? null : end !== null && end > start ? `${start}–${end}` : String(start);
  const pdfVerified = input.exact && input.pdfStatus === "VERIFIED" && page !== null;
  if (!input.exact) return {
    text: "Cita no localizada",
    tooltip: "No hay una coincidencia literal comprobada; no se puede confirmar este hallazgo.",
    missing: true,
  };
  if (pdfVerified) return {
    text: `Cita verificada en el PDF · pág. ${page}`,
    tooltip: "El servidor ha comprobado la cita en el PDF original y ha identificado su página.",
    missing: false,
  };
  const locator = typeof input.locator === "string" ? input.locator.trim() : "";
  // A non-page locator (e.g. a section) may be suggested; any page reference needs PAGE_LOCATED.
  const usefulLocator = page === null && input.pageStatus !== "PAGE_UNRESOLVED" && locator &&
    !/(?:^|[^a-z])(?:pp?\.?|p[áa]g\.?|p[áa]gina|pages?)\s*\d/i.test(locator) ? locator : null;
  return {
    text: "Cita encontrada en el texto" +
      (page !== null ? ` · pág. ${page} por confirmar` : usefulLocator ? ` · ${usefulLocator} · página por confirmar` : " · página por confirmar"),
    tooltip: "La cita coincide con el texto analizado; no se ha comprobado de forma independiente en el PDF original ni su ubicación.",
    missing: false,
  };
}

export function FindingEvidenceBadge({ testId, ...input }: EvidenceInput & { testId?: string }) {
  const state = evidenceLabel(input);
  return (
    <Badge variant={state.missing ? "destructive" : "outline"} className="whitespace-normal" title={state.tooltip}
      tabIndex={0} data-testid={testId}>
      {state.text}
    </Badge>
  );
}
