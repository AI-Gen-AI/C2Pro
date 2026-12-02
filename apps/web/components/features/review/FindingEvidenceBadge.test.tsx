import { describe, expect, it } from "vitest";
import { render, screen } from "@/src/tests/test-utils";
import { FindingEvidenceBadge } from "./FindingEvidenceBadge";

describe("A30a evidence badge", () => {
  it.each([
    { exact: true, pdfStatus: "UNVERIFIED", page: 1, locator: "p. 1, page 1", label: "Cita literal verificada en el texto analizado · pág. 1 (sugerida)", tooltip: "no se ha comprobado" },
    { exact: true, pdfStatus: "PDF_EXACT_UNIQUE", page: 8, label: "Cita verificada en el PDF · pág. 8", tooltip: "PDF original" },
    { exact: false, pdfStatus: "PDF_EXACT_UNIQUE", page: 8, label: "Cita no localizada", tooltip: "no se puede confirmar" },
    { exact: true, pdfStatus: "PDF_EXACT_UNIQUE", page: 8, pageStatus: "PAGE_UNRESOLVED", label: "Cita literal verificada en el texto analizado", tooltip: "no se ha comprobado" },
    { exact: true, pdfStatus: "PAGE_LOCATED", page: 8, label: "Cita literal verificada en el texto analizado · pág. 8 (sugerida)", tooltip: "no se ha comprobado" },
  ])("shows exactly one evidence badge: $label", ({ label, tooltip, ...input }) => {
    render(<FindingEvidenceBadge {...input} testId="evidence" />);
    const badge = screen.getByTestId("evidence");
    expect(badge).toHaveTextContent(label);
    expect(badge).toHaveAttribute("title", expect.stringContaining(tooltip));
    expect(screen.getAllByTestId("evidence")).toHaveLength(1);
    if (!input.exact) expect(badge.className).toContain("destructive");
  });
});
