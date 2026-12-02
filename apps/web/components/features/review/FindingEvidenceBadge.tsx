import { Badge } from "@/components/ui/badge";

type EvidenceInput = {
  exact: boolean;
  pdfStatus?: unknown;
  pageStatus?: unknown;
  page?: unknown;
  pageEnd?: unknown;
  locator?: unknown;
};

const VERIFIED_PDF_STATUSES = new Set([
  "PDF_EXACT_UNIQUE",
  "PDF_EXACT_REPEATED_ON_PAGE",
  "PDF_WHITESPACE_NORMALIZED_UNIQUE",
  "PDF_WHITESPACE_NORMALIZED_REPEATED_ON_PAGE",
]);

function pageNumber(value: unknown): number | null {
  const page = typeof value === "string" && /^\d+$/.test(value.trim()) ? Number(value) : value;
  return typeof page === "number" && Number.isSafeInteger(page) && page > 0 ? page : null;
}

/** A located page is not proof of verification against the PDF. */
export function evidenceLabel(input: EvidenceInput) {
  const start = input.pageStatus === "PAGE_UNRESOLVED" ? null : pageNumber(input.page);
  const end = pageNumber(input.pageEnd);
  const page = start === null ? null : end !== null && end > start ? `${start}–${end}` : String(start);
  const pdfVerified = input.exact && page !== null && input.pageStatus !== "PAGE_UNRESOLVED" &&
    typeof input.pdfStatus === "string" && VERIFIED_PDF_STATUSES.has(input.pdfStatus);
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
  const usefulLocator = page === null && input.pageStatus !== "PAGE_UNRESOLVED" && locator && !/^(?:p\.?|pág\.?|page)\s*\d+$/i.test(locator) ? locator : null;
  return {
    text: "Cita literal verificada en el texto analizado" +
      (page !== null ? ` · pág. ${page} (sugerida)` : usefulLocator ? ` · ${usefulLocator} (sugerida)` : ""),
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
