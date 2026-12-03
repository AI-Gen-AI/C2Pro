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
}

export function EvidenceViewerPanel({
  selectedDocument,
  selectedDocumentId,
  selectedRevisionId,
  highlights,
  activeHighlightId,
  onHighlightClick,
}: EvidenceViewerPanelProps) {
  const uploadDate = formatUploadDateEsES(selectedDocument?.uploadedAt);
  return (
    <Card className="h-full rounded-2xl border-border/80 bg-card/85 shadow-sm">
      <CardHeader className="border-b border-border/70">
        <div data-testid="evidence-viewer-header" className="flex items-center justify-between gap-3">
          <div className="min-w-0">
            <CardTitle className="flex min-w-0 items-center gap-2">
              <FileText className="h-5 w-5 shrink-0" />
              <span className="truncate">{selectedDocument?.name ?? "No document selected"}</span>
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
            <h3 className="font-semibold">Original {selectedDocument.extension.toUpperCase()} document</h3>
            <p className="mt-2 text-muted-foreground">
              A PDF page preview is not available for this source format.
              Verified clauses and their original text appear in the source
              panel above when extraction has produced them; C2Pro will not
              display this file as a PDF or invent a page highlight.
            </p>
          </div>
        ) : selectedDocumentId ? (
          <LazyPdfEvidenceViewer
            fileUrl={buildDocumentDownloadUrl(selectedDocumentId, selectedRevisionId)}
            highlights={highlights}
            activeHighlightId={activeHighlightId}
            onHighlightClick={onHighlightClick}
          />
        ) : (
          <div className="m-6 flex h-full flex-col items-center justify-center gap-4 rounded-2xl border border-dashed border-border/80 bg-background/80 p-10 shadow-inner">
            <div className="rounded-2xl border border-border/70 bg-muted/35 p-4 shadow-sm">
              <FileText className="h-12 w-12 text-muted-foreground" />
            </div>
            <div className="text-center">
              <h3 className="text-lg font-semibold">
                No Document Selected
              </h3>
              <p className="mt-2 text-sm text-muted-foreground">
                Select a document from the list below to view evidence.
              </p>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
