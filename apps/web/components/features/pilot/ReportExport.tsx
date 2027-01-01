"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  downloadReviewReport,
  exportErrorMessage,
  type ReviewExportFormat,
} from "@/lib/pilot-review/export-report";

const OPTIONS: Array<{ format: ReviewExportFormat; label: string; busy: string }> = [
  { format: "pdf", label: "Descargar informe (PDF)", busy: "Preparando PDF…" },
  { format: "docx", label: "Descargar informe (Word)", busy: "Preparando Word…" },
];

/** Download buttons for the review of one selected document revision. Errors are shown here, never thrown. */
export function ReportExport({
  projectId,
  documentId,
  revisionId,
}: Readonly<{ projectId: string; documentId: string; revisionId: string }>) {
  const [busy, setBusy] = useState<ReviewExportFormat | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = async (format: ReviewExportFormat) => {
    setBusy(format);
    setError(null);
    try {
      await downloadReviewReport(projectId, format, documentId, revisionId);
    } catch (caught) {
      setError(exportErrorMessage(caught));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-2" data-testid="report-export">
      <div className="flex flex-wrap gap-2">
        {OPTIONS.map(({ format, label, busy: busyLabel }) => (
          <Button
            key={format}
            type="button"
            size="sm"
            variant="outline"
            disabled={busy !== null}
            onClick={() => void run(format)}
            data-testid={`report-export-${format}`}
          >
            {busy === format ? busyLabel : label}
          </Button>
        ))}
      </div>
      {error ? (
        <p role="alert" className="text-sm text-destructive" data-testid="report-export-error">{error}</p>
      ) : null}
    </div>
  );
}
