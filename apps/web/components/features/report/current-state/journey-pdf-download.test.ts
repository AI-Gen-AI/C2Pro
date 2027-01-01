import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "@/lib/api/client";
import { downloadJourneyPdf, JOURNEY_PDF_MIME } from "./journey-pdf-download";

vi.mock("@/lib/api/client", () => ({
  apiClient: { get: vi.fn() },
}));

describe("downloadJourneyPdf", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it("uses the authenticated API client and downloads the backend PDF bytes", async () => {
    const blob = new Blob(["pdf-bytes"], { type: JOURNEY_PDF_MIME });
    vi.mocked(apiClient.get).mockResolvedValue({ data: blob });
    const createObjectURL = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:journey");
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    await downloadJourneyPdf("project-42");

    expect(apiClient.get).toHaveBeenCalledWith(
      "/projects/project-42/reports/journey.pdf",
      { responseType: "blob" },
    );
    expect(createObjectURL).toHaveBeenCalledWith(blob);
    expect(click).toHaveBeenCalledOnce();
    expect(document.querySelector('a[download="journey-project-42.pdf"]')).toBeNull();
  });
});
