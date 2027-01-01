import type { RequestedQuote } from "@/lib/pilot-review/evidence-link";
import { FileText } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LazyPdfEvidenceViewer } from "@/components/features/evidence/LazyPdfEvidenceViewer";
import type { PdfHighlight } from "@/components/features/evidence/PdfEvidenceViewer";
import type { DocumentInfo } from "@/types/document";
import {
  buildDocumentDownloadUrl,
  formatDocumentTypeLabel,
  formatUploadDateEsES,
} from "./evidence-page-utils";

interface EvidenceViewerPanelProps {
  selectedDocument: DocumentInfo | null;
  selectedDocumentId: string | null;
  selectedRevisionId?: string | null;
  highlights: PdfHighlight[];
  activeHighlightId: string | null;
  onHighlightClick: (id: string) => void;
  /** Quote to open on and highlight (from a finding or an alert). */
  quote?: RequestedQuote | null;
  /** Pilot mode: no list of raw clause chunks under the PDF (the side list of quotes replaces it). */
  hideCitedText?: boolean;
}

export function EvidenceViewerPanel({
  selectedDocument,
  selectedDocumentId,
  selectedRevisionId,
  highlights,
  activeHighlightId,
  onHighlightClick,
  quote = null,
  hideCitedText = false,
}: EvidenceViewerPanelProps) {
  const uploadDate = formatUploadDateEsES(selectedDocument?.uploadedAt);
  return (
    <Card className="h-full rounded-2xl border-border/80 bg-card/85 shadow-sm">
      <CardHeader className="border-b border-border/70">
        <div data-testid="evidence-viewer-header" className="flex items-center justify-between gap-3">
          <div className="min-w-0">
            <CardTitle className="flex min-w-0 items-center gap-2">
              <FileText className="h-5 w-5 shrink-0" />
              <span className="truncate">{selectedDocument?.name ?? "Ningún documento seleccionado"}</span>
            </CardTitle>
            {uploadDate ? (
              <p className="mt-1 text-sm text-muted-foreground">Subido el {uploadDate}</p>
            ) : null}
          </div>
          {selectedDocument ? (
            <Badge variant="outline" className="shrink-0 rounded-full bg-background/90 px-3 py-1 shadow-sm">
              {formatDocumentTypeLabel(selectedDocument.type)}
            </Badge>
          ) : null}
        </div>
      </CardHeader>
      <CardContent className="p-0">
        {selectedDocumentId && selectedDocument && selectedDocument.extension && selectedDocument.extension !== "pdf" ? (
          <div
            data-testid="evidence-native-document"
            className="m-6 rounded-xl border bg-muted/30 p-6 text-sm"
          >
            <h3 className="font-semibold">Documento original {selectedDocument.extension.toUpperCase()}</h3>
            <p className="mt-2 text-muted-foreground">
              No hay vista previa de página para este formato. Las cláusulas
              verificadas y su texto original aparecen en el panel de fuente
              cuando la extracción las ha producido; C2Pro no mostrará este
              archivo como PDF ni inventará un resaltado de página.
            </p>
          </div>
        ) : selectedDocumentId ? (
          <LazyPdfEvidenceViewer
            fileUrl={buildDocumentDownloadUrl(selectedDocumentId, selectedRevisionId)}
            highlights={highlights}
            activeHighlightId={activeHighlightId}
            onHighlightClick={onHighlightClick}
            quote={quote}
            hideCitedText={hideCitedText}
          />
        ) : (
          <div className="m-6 flex h-full flex-col items-center justify-center gap-4 rounded-2xl border border-dashed border-border/80 bg-background/80 p-10 shadow-inner">
            <div className="rounded-2xl border border-border/70 bg-muted/35 p-4 shadow-sm">
              <FileText className="h-12 w-12 text-muted-foreground" />
            </div>
            <div className="text-center">
              <h3 className="text-lg font-semibold">
                Ningún documento seleccionado
              </h3>
              <p className="mt-2 text-sm text-muted-foreground">
                Elige un documento de la lista inferior para ver la evidencia.
              </p>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
