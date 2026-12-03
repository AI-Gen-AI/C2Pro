import { apiClient } from "@/lib/api/client";

const JOURNEY_EXCEL_MIME =
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

/** Download the tenant-scoped workbook already assembled by the reporting API. */
export async function downloadJourneyExcel(projectId: string): Promise<void> {
  const response = await apiClient.get<Blob>(
    `/v1/projects/${encodeURIComponent(projectId)}/reports/journey.xlsx`,
    { responseType: "blob" },
  );
  const url = URL.createObjectURL(response.data);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `journey-${projectId}.xlsx`;
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

export { JOURNEY_EXCEL_MIME };
