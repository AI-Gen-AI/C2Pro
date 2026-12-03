import { beforeEach, describe, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { JourneyExcelDownloadButton } from "./JourneyExcelDownloadButton";

const downloadJourneyExcelMock = vi.fn();

vi.mock("./current-state/journey-excel-download", () => ({
  downloadJourneyExcel: (...args: unknown[]) => downloadJourneyExcelMock(...args),
}));

describe("JourneyExcelDownloadButton", () => {
  beforeEach(() => {
    downloadJourneyExcelMock.mockReset();
  });

  it("downloads the backend workbook and disables duplicate clicks while pending", async () => {
    const user = userEvent.setup();
    let resolveDownload: (() => void) | undefined;
    downloadJourneyExcelMock.mockImplementationOnce(
      () => new Promise<void>((resolve) => { resolveDownload = resolve; }),
    );
    renderWithProviders(<JourneyExcelDownloadButton projectId="proj-42" />);

    await user.click(screen.getByRole("button", { name: "Descargar Excel" }));
    expect(downloadJourneyExcelMock).toHaveBeenCalledWith("proj-42");
    expect(await screen.findByRole("button", { name: "Descargando Excel..." })).toBeDisabled();
    resolveDownload?.();
    await vi.waitFor(() => expect(screen.getByRole("button", { name: "Descargar Excel" })).toBeEnabled());
  });

  it("shows a Spanish recoverable error and allows another attempt", async () => {
    const user = userEvent.setup();
    downloadJourneyExcelMock.mockRejectedValueOnce(new Error("request failed"));
    downloadJourneyExcelMock.mockResolvedValueOnce(undefined);
    renderWithProviders(<JourneyExcelDownloadButton projectId="proj-42" />);

    await user.click(screen.getByRole("button", { name: "Descargar Excel" }));
    expect(await screen.findByTestId("journey-excel-download-error")).toHaveTextContent(
      "No se pudo descargar el informe Excel. Inténtalo de nuevo.",
    );
    await user.click(screen.getByRole("button", { name: "Descargar Excel" }));
    await vi.waitFor(() => expect(downloadJourneyExcelMock).toHaveBeenCalledTimes(2));
  });
});
