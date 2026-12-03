"use client";

import { useState } from "react";
import { Download, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { downloadJourneyExcel } from "./current-state/journey-excel-download";

export function JourneyExcelDownloadButton({ projectId }: { projectId: string }) {
  const [isDownloading, setIsDownloading] = useState(false);
  const [hasError, setHasError] = useState(false);

  const download = async () => {
    setIsDownloading(true);
    setHasError(false);
    try {
      await downloadJourneyExcel(projectId);
    } catch {
      setHasError(true);
    } finally {
      setIsDownloading(false);
    }
  };

  return (
    <div className="print:hidden">
      <Button variant="outline" onClick={() => void download()} disabled={isDownloading}>
        {isDownloading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden="true" /> : <Download className="mr-2 h-4 w-4" aria-hidden="true" />}
        {isDownloading ? "Descargando Excel..." : "Descargar Excel"}
      </Button>
      {hasError ? (
        <p role="alert" data-testid="journey-excel-download-error" className="mt-2 text-sm text-destructive">
          No se pudo descargar el informe Excel. Inténtalo de nuevo.
        </p>
      ) : null}
    </div>
  );
}
