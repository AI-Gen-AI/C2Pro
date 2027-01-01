import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const exportMock = vi.hoisted(() => vi.fn());

let ReportExport: typeof import("./ReportExport").ReportExport;

describe("ReportExport (P5)", () => {
  beforeEach(async () => {
    vi.resetModules();
    vi.doMock("@/lib/api/generated/project-reports/project-reports", () => ({
      exportPilotReviewApiV1ProjectsProjectIdReportsReviewFormatGet: (...a: unknown[]) => exportMock(...a),
    }));
    ({ ReportExport } = await import("./ReportExport"));
    exportMock.mockReset();
    // jsdom has no object URLs.
    URL.createObjectURL = vi.fn(() => "blob:test");
    URL.revokeObjectURL = vi.fn();
  });

  it("downloads the PDF and the Word report of the selected document revision", async () => {
    exportMock.mockResolvedValue(new Blob(["x"], { type: "application/pdf" }));
    render(<ReportExport projectId="p1" documentId="d1" revisionId="r1" />);

    fireEvent.click(screen.getByRole("button", { name: "Descargar informe (PDF)" }));
    await waitFor(() => expect(exportMock).toHaveBeenCalledWith("p1", "pdf", { document_id: "d1", document_revision_id: "r1" }));
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole("button", { name: "Descargar informe (Word)" }));
    await waitFor(() => expect(exportMock).toHaveBeenCalledWith("p1", "docx", { document_id: "d1", document_revision_id: "r1" }));
    expect(screen.queryByTestId("report-export-error")).not.toBeInTheDocument();
  });

  it("shows a Spanish loading state and disables both buttons while preparing", async () => {
    let resolve: (blob: Blob) => void = () => undefined;
    exportMock.mockReturnValue(new Promise<Blob>((r) => { resolve = r; }));
    render(<ReportExport projectId="p1" documentId="d1" revisionId="r1" />);
    fireEvent.click(screen.getByTestId("report-export-pdf"));
    expect(await screen.findByRole("button", { name: "Preparando PDF…" })).toBeDisabled();
    expect(screen.getByTestId("report-export-docx")).toBeDisabled();
    resolve(new Blob(["x"]));
    await waitFor(() => expect(screen.getByTestId("report-export-docx")).toBeEnabled());
  });

  it("a 4xx says the report is not available because results are incomplete", async () => {
    exportMock.mockRejectedValue({ response: { status: 404 } });
    render(<ReportExport projectId="p1" documentId="d1" revisionId="r1" />);
    fireEvent.click(screen.getByTestId("report-export-docx"));
    expect(await screen.findByTestId("report-export-error")).toHaveTextContent("Informe no disponible: resultados incompletos");
    expect(screen.getByTestId("report-export-docx")).toBeEnabled();
  });

  it("any other failure is a retryable download error", async () => {
    exportMock.mockRejectedValue({ response: { status: 502 } });
    render(<ReportExport projectId="p1" documentId="d1" revisionId="r1" />);
    fireEvent.click(screen.getByTestId("report-export-pdf"));
    expect(await screen.findByTestId("report-export-error")).toHaveTextContent("No se pudo descargar el informe");
  });
});
