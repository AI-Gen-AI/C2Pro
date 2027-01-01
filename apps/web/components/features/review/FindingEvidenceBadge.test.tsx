import { describe, expect, it } from "vitest";
import { render, screen } from "@/src/tests/test-utils";
import { FindingEvidenceBadge, evidenceLabel } from "./FindingEvidenceBadge";

const BASE = "Cita encontrada en el texto";
const TEXT_ONLY = `${BASE} · página por confirmar`;

describe("A30a evidence badge", () => {
  it.each([
    // N2 exact, PDF unverified: a page is only suggested, and only when the server located it.
    { exact: true, pdfStatus: "UNVERIFIED", pageStatus: "PAGE_LOCATED", page: 1, locator: "p. 1, page 1", label: `${BASE} · pág. 1 por confirmar`, tooltip: "no se ha comprobado" },
    // Only the explicit server projection VERIFIED plus PAGE_LOCATED supports a PDF claim.
    { exact: true, pdfStatus: "VERIFIED", pageStatus: "PAGE_LOCATED", page: 8, label: "Cita verificada en el PDF · pág. 8", tooltip: "PDF original" },
    { exact: false, pdfStatus: "PDF_EXACT_UNIQUE", page: 8, label: "Cita no localizada", tooltip: "no se puede confirmar" },
    { exact: true, pdfStatus: "PDF_EXACT_UNIQUE", page: 8, pageStatus: "PAGE_UNRESOLVED", label: TEXT_ONLY, tooltip: "no se ha comprobado" },
    // #1339: PAGE_LOCATED with the PDF UNVERIFIED is a suggested page, never PDF verification.
    { exact: true, pdfStatus: "UNVERIFIED", pageStatus: "PAGE_LOCATED", page: 8, label: `${BASE} · pág. 8 por confirmar`, tooltip: "no se ha comprobado" },
  ])("shows exactly one evidence badge: $label", ({ label, tooltip, ...input }) => {
    render(<FindingEvidenceBadge {...input} testId="evidence" />);
    const badge = screen.getByTestId("evidence");
    expect(badge).toHaveTextContent(label);
    expect(badge.textContent).toBe(label);
    expect(badge).toHaveAttribute("title", expect.stringContaining(tooltip));
    expect(screen.getAllByTestId("evidence")).toHaveLength(1);
    if (!input.exact) expect(badge.className).toContain("destructive");
  });
});

describe("GPT-6 corrective: never claim PDF verification or a page without positive server status", () => {
  it.each([
    { name: "page_status missing although the PDF is VERIFIED", input: { exact: true, pdfStatus: "VERIFIED", page: 8 } },
    { name: "page_status unknown although the PDF is VERIFIED", input: { exact: true, pdfStatus: "VERIFIED", pageStatus: "PAGE_GUESSED", page: 8 } },
    { name: "page_status contradictory (UNRESOLVED) although the PDF is VERIFIED", input: { exact: true, pdfStatus: "VERIFIED", pageStatus: "PAGE_UNRESOLVED", page: 8 } },
    { name: "PAGE_LOCATED and VERIFIED but no page number", input: { exact: true, pdfStatus: "VERIFIED", pageStatus: "PAGE_LOCATED" } },
    { name: "PAGE_LOCATED and VERIFIED but a non-numeric page", input: { exact: true, pdfStatus: "VERIFIED", pageStatus: "PAGE_LOCATED", page: "eight" } },
    { name: "original_pdf_quote_status missing and page_status missing", input: { exact: true, page: 8 } },
    { name: "legacy PDF_EXACT_UNIQUE without page_status", input: { exact: true, pdfStatus: "PDF_EXACT_UNIQUE", page: 8 } },
    { name: "a page-like locator without PAGE_LOCATED", input: { exact: true, pdfStatus: "UNVERIFIED", locator: "p. 8" } },
    { name: "a page-like locator with extra text and no page_status", input: { exact: true, locator: "p. 1, page 1" } },
  ])("text-only label when $name", ({ input }) => {
    render(<FindingEvidenceBadge {...input} testId="evidence" />);
    const badge = screen.getByTestId("evidence");
    expect(badge.textContent).toBe(TEXT_ONLY);
    expect(badge).not.toHaveTextContent(/PDF|pág\./);
    expect(badge).toHaveAttribute("title", expect.stringContaining("no se ha comprobado de forma independiente en el PDF original"));
    expect(badge.className).not.toContain("destructive");
  });

  it.each([
    { name: "original_pdf_quote_status missing", input: { exact: true, pageStatus: "PAGE_LOCATED", page: 3 } },
    { name: "original_pdf_quote_status unknown", input: { exact: true, pdfStatus: "PDF_EXACT_UNIQUE", pageStatus: "PAGE_LOCATED", page: 3 } },
    { name: "original_pdf_quote_status not the exact VERIFIED literal", input: { exact: true, pdfStatus: "verified", pageStatus: "PAGE_LOCATED", page: 3 } },
    { name: "original_pdf_quote_status boolean true", input: { exact: true, pdfStatus: true, pageStatus: "PAGE_LOCATED", page: "3" } },
  ])("a located page stays a suggestion when $name", ({ input }) => {
    render(<FindingEvidenceBadge {...input} testId="evidence" />);
    expect(screen.getByTestId("evidence").textContent).toBe(`${BASE} · pág. 3 por confirmar`);
  });

  it("shows a located page range only for a verified PDF quote", () => {
    expect(evidenceLabel({ exact: true, pdfStatus: "VERIFIED", pageStatus: "PAGE_LOCATED", page: 8, pageEnd: 9 }).text)
      .toBe("Cita verificada en el PDF · pág. 8–9");
    expect(evidenceLabel({ exact: true, pdfStatus: "UNVERIFIED", pageStatus: "PAGE_LOCATED", page: 8, pageEnd: 9 }).text)
      .toBe(`${BASE} · pág. 8–9 por confirmar`);
    expect(evidenceLabel({ exact: true, pdfStatus: "VERIFIED", page: 8, pageEnd: 9 }).text).toBe(TEXT_ONLY);
  });

  it("keeps a non-page locator as a suggestion and drops it when the page is unresolved", () => {
    expect(evidenceLabel({ exact: true, locator: "Section 2.3" }).text).toBe(`${BASE} · Section 2.3 · página por confirmar`);
    expect(evidenceLabel({ exact: true, pageStatus: "PAGE_UNRESOLVED", locator: "Section 2.3" }).text).toBe(TEXT_ONLY);
  });

  it.each([
    { exact: false, pdfStatus: "VERIFIED", pageStatus: "PAGE_LOCATED", page: 8 },
    { exact: false },
  ])("no N2 match is always the red 'Cita no localizada', whatever the PDF fields say", (input) => {
    render(<FindingEvidenceBadge {...input} testId="evidence" />);
    const badge = screen.getByTestId("evidence");
    expect(badge.textContent).toBe("Cita no localizada");
    expect(badge.className).toContain("destructive");
  });
});
