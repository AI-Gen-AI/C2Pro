import { useEffect } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@/src/tests/test-utils";

const textItems = vi.hoisted(() => ({ current: [] as Array<{ str: string }> }));

vi.mock("react-pdf", () => ({
  pdfjs: { GlobalWorkerOptions: {}, version: "0" },
  Document: ({ children, onLoadSuccess }: { children: React.ReactNode; onLoadSuccess: (d: { numPages: number }) => void }) => {
    useEffect(() => { onLoadSuccess({ numPages: 74 }); }, [onLoadSuccess]);
    return <div>{children}</div>;
  },
  Page: ({ onGetTextSuccess }: { onGetTextSuccess?: (c: { items: object[] }) => void }) => {
    useEffect(() => { onGetTextSuccess?.({ items: textItems.current }); }, [onGetTextSuccess]);
    return <div data-testid="mock-page" />;
  },
}));

import { PDFViewer } from "./PDFViewer";

afterEach(cleanup);

const quote = { page: 1, text: "Las penalizaciones no tendrán límite.", status: "VERIFIED_EXACT" as const };

describe("F6 scanned contract (no text layer)", () => {
  it("shows the literal quote, its status and the scanned notice when the page has no text", async () => {
    textItems.current = [];
    render(<PDFViewer file="blob:x" quoteHighlight={quote} />);
    const panel = await screen.findByTestId("scanned-quote-panel");
    expect(panel).toHaveTextContent("Contrato escaneado: la cita está en esta página; el resaltado exacto aún no está disponible para documentos escaneados.");
    expect(screen.getByTestId("scanned-quote-text")).toHaveTextContent("Las penalizaciones no tendrán límite.");
    expect(screen.getByTestId("scanned-quote-status")).toHaveTextContent("Cita localizada en el documento");
  });

  it("keeps the exact text highlighting (no scanned panel) when the page has a text layer", async () => {
    textItems.current = [{ str: "Las penalizaciones no tendrán límite." }];
    render(<PDFViewer file="blob:x" quoteHighlight={quote} />);
    await screen.findByTestId("mock-page");
    expect(screen.queryByTestId("scanned-quote-panel")).not.toBeInTheDocument();
  });

  it("draws the normalised boxes of the quote that belong to the current page", async () => {
    textItems.current = [];
    render(<PDFViewer file="blob:x" quoteHighlight={{
      ...quote,
      boxes: [{ page: 1, x0: 0.1, y0: 0.2, x1: 0.5, y1: 0.25 }, { page: 2, x0: 0.1, y0: 0.1, x1: 0.2, y1: 0.2 }],
    }} />);
    const boxes = await screen.findAllByTestId("quote-box");
    expect(boxes).toHaveLength(1);
    expect(boxes[0]).toHaveStyle({ left: "10%", top: "20%", width: "40%" });
  });
});
