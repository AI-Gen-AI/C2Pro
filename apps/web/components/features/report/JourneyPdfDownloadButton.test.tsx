import { beforeEach, describe, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { JourneyPdfDownloadButton } from "./JourneyPdfDownloadButton";

const downloadJourneyPdfMock = vi.fn();

vi.mock("./current-state/journey-pdf-download", () => ({
  downloadJourneyPdf: (...args: unknown[]) => downloadJourneyPdfMock(...args),
}));

describe("JourneyPdfDownloadButton", () => {
  beforeEach(() => {
    downloadJourneyPdfMock.mockReset();
  });

  it("downloads the backend PDF and disables duplicate clicks while pending", async () => {
    const user = userEvent.setup();
    let resolveDownload: (() => void) | undefined;
    downloadJourneyPdfMock.mockImplementationOnce(
      () => new Promise<void>((resolve) => { resolveDownload = resolve; }),
    );
    renderWithProviders(<JourneyPdfDownloadButton projectId="proj-42" />);

    await user.click(screen.getByRole("button", { name: "Descargar PDF" }));
    expect(downloadJourneyPdfMock).toHaveBeenCalledWith("proj-42");
    expect(await screen.findByRole("button", { name: "Descargando PDF..." })).toBeDisabled();
    resolveDownload?.();
    await vi.waitFor(() => expect(screen.getByRole("button", { name: "Descargar PDF" })).toBeEnabled());
  });

  it("shows a Spanish recoverable error and allows another attempt", async () => {
    const user = userEvent.setup();
    downloadJourneyPdfMock.mockRejectedValueOnce(new Error("request failed"));
    downloadJourneyPdfMock.mockResolvedValueOnce(undefined);
    renderWithProviders(<JourneyPdfDownloadButton projectId="proj-42" />);

    await user.click(screen.getByRole("button", { name: "Descargar PDF" }));
    expect(await screen.findByTestId("journey-pdf-download-error")).toHaveTextContent(
      "No se pudo descargar el informe PDF. Inténtalo de nuevo.",
    );
    await user.click(screen.getByRole("button", { name: "Descargar PDF" }));
    await vi.waitFor(() => expect(downloadJourneyPdfMock).toHaveBeenCalledTimes(2));
  });
});
