import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "@/lib/api/client";
import { downloadJourneyExcel, JOURNEY_EXCEL_MIME } from "./journey-excel-download";

vi.mock("@/lib/api/client", () => ({
  apiClient: { get: vi.fn() },
}));

describe("downloadJourneyExcel", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it("uses the authenticated API client and downloads the backend workbook bytes", async () => {
    const blob = new Blob(["xlsx-bytes"], { type: JOURNEY_EXCEL_MIME });
    vi.mocked(apiClient.get).mockResolvedValue({ data: blob });
    const createObjectURL = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:journey");
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    await downloadJourneyExcel("project-42");

    expect(apiClient.get).toHaveBeenCalledWith(
      "/v1/projects/project-42/reports/journey.xlsx",
      { responseType: "blob" },
    );
    expect(createObjectURL).toHaveBeenCalledWith(blob);
    expect(click).toHaveBeenCalledOnce();
    expect(document.querySelector('a[download="journey-project-42.xlsx"]')).toBeNull();
  });
});
