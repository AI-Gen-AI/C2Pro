/**
 * Regression: the evidence viewer header must only show user-facing info
 * (file name, document type, upload date es-ES) and never leak watermark
 * metadata (pseudonym id, environment, ISO timestamp, redaction markers).
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, within } from "@testing-library/react";
import { render, screen } from "@/src/tests/test-utils";
import type { DocumentInfo } from "@/types/document";

vi.mock("@/components/evidence/pdf/PDFViewer", () => ({
  PDFViewer: () => <div data-testid="react-pdf-viewer-proxy" />,
}));

vi.mock("@/components/features/evidence/LazyPdfEvidenceViewer", async () => {
  const { PdfEvidenceViewer } =
    await import("@/components/features/evidence/PdfEvidenceViewer");
  return { LazyPdfEvidenceViewer: PdfEvidenceViewer };
});

import { EvidenceViewerPanel } from "@/components/features/evidence/EvidenceViewerPanel";

const doc: DocumentInfo = {
  id: "doc-1",
  name: "Sample Construction Contract.pdf",
  type: "contract",
  extension: "pdf",
  url: "/api/documents/doc-1/download",
  uploadedAt: new Date("2026-12-03T23:29:46.450Z"),
};

const longText =
  "SAMPLE CONSTRUCTION CONTRACT Between ABC Constructions and the Owner ".repeat(
    10,
  );

function renderPanel() {
  return render(
    <EvidenceViewerPanel
      selectedDocument={doc}
      selectedDocumentId="doc-1"
      highlights={[
        {
          id: "h1",
          clauseId: "1.1",
          page: 1,
          text: longText,
          severity: "critical",
        },
      ]}
      activeHighlightId={null}
      onHighlightClick={() => undefined}
    />,
  );
}

describe("EvidenceViewerPanel header", () => {
  afterEach(() => {
    cleanup();
    window.sessionStorage.clear();
  });

  it("shows file name, document type and Europe/Madrid upload date in Spanish", async () => {
    renderPanel();
    const header = screen.getByTestId("evidence-viewer-header");
    expect(
      within(header).getByText("Sample Construction Contract.pdf"),
    ).toBeInTheDocument();
    expect(within(header).getByText("Contract")).toBeInTheDocument();
    expect(header).toHaveTextContent(/4 dic 2026/);
  });

  it("never renders watermark metadata or redaction markers in the header", async () => {
    renderPanel();
    await screen.findByTestId("evidence-watermark-overlay");
    const header = screen.getByTestId("evidence-viewer-header");
    expect(header.textContent).not.toMatch(/USR-/);
    expect(header.textContent).not.toMatch(/production|staging|local/i);
    expect(header.textContent).not.toMatch(/\[redacted-/);
    expect(header.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}T/);
  });

  it("keeps the watermark out of the document flow, with an unredacted ISO timestamp and no environment", async () => {
    renderPanel();
    const overlay = await screen.findByTestId("evidence-watermark-overlay");
    expect(overlay.className).toContain("absolute");
    expect(overlay.textContent).toMatch(/USR-/);
    expect(overlay.textContent).toMatch(
      /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z/,
    );
    expect(overlay.textContent).not.toMatch(/\[redacted-/);
    expect(overlay.textContent).not.toMatch(/production|staging|local/i);
    expect(overlay).toHaveAttribute("aria-hidden", "true");
  });

  it("renders cited source text as a labelled, truncated list", async () => {
    renderPanel();
    expect(await screen.findByText("Texto citado del documento")).toBeInTheDocument();
    const chip = screen.getByTestId("highlight-h1");
    expect(chip.className).toContain("line-clamp-2");
    expect(chip).toHaveAttribute("title", longText);
  });
});
