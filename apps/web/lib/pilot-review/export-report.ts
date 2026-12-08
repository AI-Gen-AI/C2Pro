import { exportPilotReviewApiV1ProjectsProjectIdReportsReviewFormatGet } from "@/lib/api/generated/project-reports/project-reports";

export type ReviewExportFormat = "pdf" | "docx";

export const EXPORT_UNAVAILABLE = "Informe no disponible: resultados incompletos";
export const EXPORT_FAILED = "No se pudo descargar el informe. Inténtalo de nuevo en unos minutos.";

/** A 4xx answer means the selected revision has no complete review to export; anything else is a transient failure. */
export function exportErrorMessage(error: unknown): string {
  const status = (error as { response?: { status?: unknown } } | null)?.response?.status;
  return typeof status === "number" && status >= 400 && status < 500 ? EXPORT_UNAVAILABLE : EXPORT_FAILED;
}

/** Download the review report of ONE document revision (P5: `reports/review.{format}`). Throws on any non-2xx. */
export async function downloadReviewReport(
  projectId: string,
  format: ReviewExportFormat,
  documentId: string,
  revisionId: string,
): Promise<void> {
  const blob = await exportPilotReviewApiV1ProjectsProjectIdReportsReviewFormatGet(projectId, format, {
    document_id: documentId,
    document_revision_id: revisionId,
  });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `informe-revision-${revisionId}.${format}`;
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
