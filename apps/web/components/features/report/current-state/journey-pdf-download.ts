import { apiClient } from "@/lib/api/client";

const JOURNEY_PDF_MIME = "application/pdf";

/** Download the tenant-scoped executive PDF already rendered by the reporting API. */
export async function downloadJourneyPdf(projectId: string): Promise<void> {
  const response = await apiClient.get<Blob>(
    `/projects/${encodeURIComponent(projectId)}/reports/journey.pdf`,
    { responseType: "blob" },
  );
  const url = URL.createObjectURL(response.data);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `journey-${projectId}.pdf`;
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

export { JOURNEY_PDF_MIME };
