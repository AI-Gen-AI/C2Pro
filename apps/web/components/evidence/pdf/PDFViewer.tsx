'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { TechnicalDetail } from "@/components/ui/technical-detail";
import { friendlyError } from "@/lib/ui/user-messages";
import { Document, Page, pdfjs } from 'react-pdf';
import 'react-pdf/dist/Page/AnnotationLayer.css';
import 'react-pdf/dist/Page/TextLayer.css';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { HighlightLayer } from './HighlightLayer';
import type { RequestedQuote } from "@/lib/pilot-review/evidence-link";
import { quoteStatusLabel } from "@/lib/pilot-review/findings";
import { AuthenticatedPdfSource } from './AuthenticatedPdfSource';
import { QUOTE_MARK_ATTRIBUTE, locateQuoteItems, renderTextItem } from './quote-locator';
import type { Highlight } from '@/types/highlight';
import { cn } from '@/lib/utils';
import {
  ChevronLeft,
  ChevronRight,
  ZoomIn,
  ZoomOut,
  RotateCw,
  Download,
  AlertCircle,
  FileText,
} from 'lucide-react';

// Configure PDF.js worker (local mjs build for Next.js).
// This resolves the worker from the app's own `pdfjs-dist`, so that package MUST
// stay pinned to the exact version react-pdf imports as its API — PDF.js throws
// on any API/worker version skew when a document opens (see TASK-QA-340 and
// PDFViewer.worker-version.test.ts).
pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  'pdfjs-dist/build/pdf.worker.min.mjs',
  import.meta.url
).toString();

export interface PDFViewerProps {
  /** URL or file path to the PDF document */
  file?: string | File | null;
  /**
   * Extra HTTP headers sent by pdf.js when `file` is a URL string — e.g.
   * `{ Authorization: "Bearer <token>" }` for an authenticated backend download.
   * Without this, pdf.js fetches the URL with no credentials and the request 401s.
   */
  httpHeaders?: Record<string, string>;
  /** Where the same PDF can be opened in a new tab (browser viewer), offered when loading is slow or fails. */
  fallbackUrl?: string;
  /** Load an authorized document once into viewer-local memory. */
  requiresAuthenticatedDownload?: boolean;
  /** Initial page number (1-indexed) */
  initialPage?: number;
  /** Initial zoom scale (1.0 = 100%) */
  initialScale?: number;
  /** Whether to show page controls */
  showControls?: boolean;
  /** Whether to show zoom controls */
  showZoomControls?: boolean;
  /** Highlights to render on the PDF */
  highlights?: Highlight[];
  /** Currently active/focused highlight ID */
  activeHighlightId?: string | null;
  /**
   * A quoted passage to highlight in the page text. When `page` is set the highlight only shows on that page.
   * The quote is found in the PDF's own text layer, so it needs no coordinates.
   */
  quoteHighlight?: RequestedQuote | null;
  /** Callback when page changes */
  onPageChange?: (pageNumber: number) => void;
  /** Callback when scale changes */
  onScaleChange?: (scale: number) => void;
  /** Callback when document loads successfully */
  onDocumentLoadSuccess?: (numPages: number) => void;
  /** Callback when document fails to load */
  onDocumentLoadError?: (error: Error) => void;
  /** Callback when a highlight is clicked */
  onHighlightClick?: (highlightId: string, entityId: string) => void;
  /** CSS class for the container */
  className?: string;
  /** Minimum zoom scale */
  minScale?: number;
  /** Maximum zoom scale */
  maxScale?: number;
  /** Zoom step increment */
  zoomStep?: number;
}

export function PDFViewer(props: PDFViewerProps) {
  if (props.requiresAuthenticatedDownload) {
    if (typeof props.file !== "string" || !props.file) {
      return <p role="alert">Documento no disponible.</p>;
    }
    return (
      <AuthenticatedPdfSource url={props.file}>
        {(source) => <PDFViewerContent {...props} file={source} httpHeaders={undefined} fallbackUrl={props.file as string} />}
      </AuthenticatedPdfSource>
    );
  }
  return <PDFViewerContent {...props} />;
}

/** pdf.js opening the document (xref + first page) takes seconds even for a 37 MB scan; past this it is stuck. */
const DOCUMENT_OPEN_TIMEOUT_MS = 60_000;

function PDFViewerContent({
  file,
  fallbackUrl,
  httpHeaders,
  initialPage = 1,
  initialScale = 1.0,
  showControls = true,
  showZoomControls = true,
  highlights = [],
  activeHighlightId = null,
  quoteHighlight = null,
  onPageChange,
  onScaleChange,
  onDocumentLoadSuccess,
  onDocumentLoadError,
  onHighlightClick,
  className,
  minScale = 0.5,
  maxScale = 3.0,
  zoomStep = 0.1,
}: PDFViewerProps) {
  const [numPages, setNumPages] = useState<number>(0);
  const [pageNumber, setPageNumber] = useState<number>(initialPage);
  const [scale, setScale] = useState<number>(initialScale);
  const [rotation, setRotation] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<Error | null>(null);
  const [pageDimensions, setPageDimensions] = useState<{
    width: number;
    height: number;
  } | null>(null);
  const [openProgress, setOpenProgress] = useState<{ loaded: number; total: number | null } | null>(null);
  const [openTimedOut, setOpenTimedOut] = useState(false);
  const [openAttempt, setOpenAttempt] = useState(0);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const quoteText = quoteHighlight?.text ?? null;
  const quotePage = quoteHighlight?.page ?? null;
  const quoteAppliesHere = quoteText !== null && (quotePage === null || quotePage === pageNumber);
  // The text of the page that was just drawn. Kept whatever the quote is: the viewer is no longer remounted when
  // another citation is clicked, so a page already drawn must still be searchable for the new quote. A scanned
  // (OCR'd) contract has no text layer at all (hasText false).
  const [pageText, setPageText] = useState<{ page: number; strings: Array<string | null>; hasText: boolean } | null>(null);
  const quoteBoxes = (quoteHighlight?.boxes ?? []).filter((box) => box.page === pageNumber);

  const onGetTextSuccess = useCallback(
    (content: { items: ReadonlyArray<object> }) => {
      const strings = content.items.map((item) =>
        'str' in item && typeof item.str === 'string' ? item.str : null,
      );
      setPageText({ page: pageNumber, strings, hasText: strings.some((str) => str !== null && str.trim() !== '') });
    },
    [pageNumber],
  );

  // Indices of the text items of the current page that belong to the requested quote.
  const quoteItems = useMemo<ReadonlySet<number>>(
    () => (quoteAppliesHere && quoteText !== null && pageText?.page === pageNumber
      ? locateQuoteItems(pageText.strings, quoteText)
      : new Set<number>()),
    [quoteAppliesHere, quoteText, pageText, pageNumber],
  );

  const customTextRenderer = useCallback(
    ({ str, itemIndex }: { str: string; itemIndex: number }) => renderTextItem(str, quoteItems.has(itemIndex)),
    [quoteItems],
  );

  // Bring the highlighted passage into view once the text layer has drawn it.
  useEffect(() => {
    if (quoteItems.size === 0) return;
    const timer = setTimeout(() => {
      scrollContainerRef.current
        ?.querySelector<HTMLElement>(`[${QUOTE_MARK_ATTRIBUTE}]`)
        ?.scrollIntoView?.({ block: 'center', behavior: 'smooth' });
    }, 50);
    return () => clearTimeout(timer);
  }, [quoteItems, pageNumber]);

  // When `file` is a URL and auth headers are supplied, hand pdf.js a source
  // object so the fetch carries them (fixes the 401 on authenticated backend
  // downloads). Memoized so the object identity is stable — react-pdf reloads
  // the document whenever the `file` prop identity changes.
  const documentFile = useMemo(
    () =>
      typeof file === 'string' && httpHeaders && Object.keys(httpHeaders).length > 0
        ? { url: file, httpHeaders }
        : file,
    [file, httpHeaders],
  );

  // Revision-pinned deep links update the page, but must NOT put an
  // already-loaded document back into 'loading' while its file is unchanged.
  useEffect(() => {
    setPageNumber(initialPage);
  }, [file, initialPage]);

  // Only a new PDF file or initial zoom configuration resets load state.
  useEffect(() => {
    setScale(initialScale);
    setRotation(0);
    setLoading(true);
    setError(null);
    setPageDimensions(null);
  }, [file, initialScale]);

  useEffect(() => {
    if (!activeHighlightId) return;
    const activeHighlight = highlights.find((h) => h.id === activeHighlightId);
    if (activeHighlight && activeHighlight.page !== pageNumber) {
      setPageNumber(activeHighlight.page);
      onPageChange?.(activeHighlight.page);
      return;
    }
    const container = scrollContainerRef.current;
    if (!container) return;

    const highlight = container.querySelector<HTMLElement>(
      `[data-highlight-id="${activeHighlightId}"]`
    );
    if (!highlight) return;

    const containerRect = container.getBoundingClientRect();
    const highlightRect = highlight.getBoundingClientRect();
    const offsetTop =
      highlightRect.top - containerRect.top + container.scrollTop - 24;

    container.scrollTo({ top: offsetTop, behavior: 'smooth' });
  }, [activeHighlightId, highlights, pageNumber, scale, onPageChange]);

  // A document that never opens must not leave the screen on "Cargando" for ever.
  useEffect(() => {
    if (!file || !loading) return;
    setOpenTimedOut(false);
    const timer = setTimeout(() => setOpenTimedOut(true), DOCUMENT_OPEN_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }, [file, loading, openAttempt]);

  function onDocumentLoad({ numPages }: { numPages: number }) {
    setOpenTimedOut(false);
    setNumPages(numPages);
    setLoading(false);
    setError(null);
    onDocumentLoadSuccess?.(numPages);
  }

  function onDocumentError(error: Error) {
    console.error('Error loading PDF:', error);
    setError(error);
    setLoading(false);
    onDocumentLoadError?.(error);
  }

  function changePage(offset: number) {
    const newPage = Math.min(Math.max(1, pageNumber + offset), numPages);
    setPageNumber(newPage);
    onPageChange?.(newPage);
  }

  function previousPage() {
    changePage(-1);
  }

  function nextPage() {
    changePage(1);
  }

  function zoomIn() {
    const newScale = Math.min(scale + zoomStep, maxScale);
    setScale(newScale);
    onScaleChange?.(newScale);
  }

  function zoomOut() {
    const newScale = Math.max(scale - zoomStep, minScale);
    setScale(newScale);
    onScaleChange?.(newScale);
  }

  function resetZoom() {
    setScale(1.0);
    onScaleChange?.(1.0);
  }

  function rotate() {
    setRotation((prev) => (prev + 90) % 360);
  }

  function downloadPDF() {
    if (typeof file === 'string') {
      const link = document.createElement('a');
      link.href = file;
      link.download = file.startsWith('blob:') ? 'document.pdf' : file.split('/').pop() || 'document.pdf';
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
    }
  }

  const scalePercentage = Math.round(scale * 100);
  const canZoomIn = scale < maxScale;
  const canZoomOut = scale > minScale;
  const canGoPrevious = pageNumber > 1;
  const canGoNext = pageNumber < numPages;

  return (
    <div className={cn('flex flex-col h-full', className)}>
      {/* Toolbar */}
      {showControls && (
        <div className="flex items-center justify-between border-b bg-background p-3 shrink-0">
          <div className="flex items-center gap-2">
            {/* Page Navigation */}
            <div className="flex items-center gap-1">
              <Button
                variant="outline"
                size="sm"
                onClick={previousPage}
                disabled={!canGoPrevious || loading}
                className="h-8 w-8 p-0"
              >
                <ChevronLeft className="h-4 w-4" />
              </Button>
              <div className="flex items-center gap-1 px-2 text-sm">
                <span className="font-medium">{pageNumber}</span>
                <span className="text-muted-foreground">/</span>
                <span className="text-muted-foreground">{numPages || '?'}</span>
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={nextPage}
                disabled={!canGoNext || loading}
                className="h-8 w-8 p-0"
              >
                <ChevronRight className="h-4 w-4" />
              </Button>
            </div>

            {showZoomControls && (
              <>
                <div className="h-6 w-px bg-border mx-2" />
                {/* Zoom Controls */}
                <div className="flex items-center gap-1">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={zoomOut}
                    disabled={!canZoomOut || loading}
                    className="h-8 w-8 p-0"
                  >
                    <ZoomOut className="h-4 w-4" />
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={resetZoom}
                    disabled={loading}
                    className="h-8 px-2 text-xs font-medium"
                  >
                    {scalePercentage}%
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={zoomIn}
                    disabled={!canZoomIn || loading}
                    className="h-8 w-8 p-0"
                  >
                    <ZoomIn className="h-4 w-4" />
                  </Button>
                </div>

                <div className="h-6 w-px bg-border mx-2" />
                {/* Additional Controls */}
                <div className="flex items-center gap-1">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={rotate}
                    disabled={loading}
                    className="h-8 w-8 p-0"
                  >
                    <RotateCw className="h-4 w-4" />
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={downloadPDF}
                    disabled={loading || typeof file !== 'string'}
                    className="h-8 w-8 p-0"
                  >
                    <Download className="h-4 w-4" />
                  </Button>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* PDF Document Container */}
      <div
        ref={scrollContainerRef}
        className="flex-1 overflow-auto bg-muted/30 p-4"
      >
        <div className="flex justify-center">
          {error ? (
            <Alert variant="destructive" className="max-w-md">
              <AlertCircle className="h-4 w-4" />
              <AlertTitle>
                {quoteHighlight ? 'Cita no disponible para esta versión del documento' : 'No se pudo cargar el PDF'}
              </AlertTitle>
              <AlertDescription>
                {friendlyError(error, 'No se pudo cargar el documento')}
                <TechnicalDetail error={error} />
                <div className="mt-2">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      setError(null);
                      setLoading(true);
                    }}
                  >
                    Reintentar
                  </Button>
                  {fallbackUrl ? (
                    <a href={fallbackUrl} target="_blank" rel="noopener noreferrer" className="ml-3 underline text-sm"
                      data-testid="pdf-open-new-tab">
                      Abrir el PDF en una pestaña nueva
                    </a>
                  ) : null}
                </div>
              </AlertDescription>
            </Alert>
          ) : openTimedOut && loading ? (
            <Alert variant="destructive" className="max-w-md" data-testid="pdf-open-timeout">
              <AlertCircle className="h-4 w-4" />
              <AlertTitle>El documento no termina de abrirse</AlertTitle>
              <AlertDescription>
                Es un archivo muy grande o el visor no puede procesarlo.
                <div className="mt-2 flex flex-wrap items-center gap-3">
                  <Button variant="outline" size="sm" onClick={() => { setOpenTimedOut(false); setOpenAttempt((n) => n + 1); }}>
                    Reintentar
                  </Button>
                  {fallbackUrl ? (
                    <a href={fallbackUrl} target="_blank" rel="noopener noreferrer" className="underline text-sm"
                      data-testid="pdf-open-new-tab">
                      Abrir el PDF en una pestaña nueva
                    </a>
                  ) : null}
                </div>
              </AlertDescription>
            </Alert>
          ) : !file ? (
            <div className="flex flex-col items-center gap-4 p-8">
              <FileText className="h-16 w-16 text-muted-foreground animate-pulse" />
              <p className="text-sm text-muted-foreground">
                Documento no disponible.
              </p>
            </div>
          ) : (
            <Document
              key={openAttempt}
              file={documentFile}
              onLoadProgress={({ loaded, total }) => setOpenProgress({ loaded, total: Number.isFinite(total) && total > 0 ? total : null })}
              onLoadSuccess={onDocumentLoad}
              onLoadError={onDocumentError}
              loading={
                <div className="flex flex-col items-center gap-4 p-8">
                  <FileText className="h-16 w-16 text-muted-foreground animate-pulse" />
                  <div className="space-y-2">
                    <Skeleton className="h-8 w-64" />
                    <Skeleton className="h-96 w-[600px]" />
                  </div>
                  <p className="text-sm text-muted-foreground" data-testid="pdf-opening">
                    Cargando el documento…
                    {openProgress && openProgress.loaded > 0
                      ? ` ${Math.round(openProgress.loaded / (1024 * 1024))}${openProgress.total ? ` de ${Math.round(openProgress.total / (1024 * 1024))}` : ""} MB leídos`
                      : ""}
                  </p>
                </div>
              }
              error={
                <Alert variant="destructive" className="max-w-md">
                  <AlertCircle className="h-4 w-4" />
                  <AlertTitle>No se pudo cargar el PDF</AlertTitle>
                  <AlertDescription>
                    No se pudo cargar el documento. Comprueba el archivo e inténtalo de nuevo.
                  </AlertDescription>
                </Alert>
              }
              className="pdf-document"
            >
              <div className="relative">
                {quoteAppliesHere && quoteText !== null && pageText?.page === pageNumber && !pageText.hasText ? (
                  <div role="note" data-testid="scanned-quote-panel"
                    className="mb-3 space-y-1 rounded-md border-2 border-amber-500 bg-amber-50 p-3 text-sm text-amber-950">
                    <p className="font-semibold">Contrato escaneado: la cita está en esta página; el resaltado exacto aún no está disponible para documentos escaneados.</p>
                    <blockquote className="border-l-4 border-amber-500 pl-3 italic" data-testid="scanned-quote-text">{quoteText}</blockquote>
                    <p className="text-xs" data-testid="scanned-quote-status">{quoteStatusLabel(quoteHighlight?.status ?? null)}</p>
                  </div>
                ) : null}
                <div className="relative inline-block">
                <Page
                  pageNumber={pageNumber}
                  scale={scale}
                  rotate={rotation}
                  renderTextLayer={true}
                  renderAnnotationLayer={true}
                  onGetTextSuccess={onGetTextSuccess}
                  {...(quoteText !== null ? { customTextRenderer } : {})}
                  onRenderSuccess={(page) => {
                    const viewport = page.getViewport({ scale: 1 });
                    setPageDimensions({
                      width: viewport.width,
                      height: viewport.height,
                    });
                  }}
                  loading={
                    <div className="flex flex-col items-center justify-center gap-2 p-8" data-testid="pdf-page-loading">
                      <Skeleton className="h-[842px] w-[595px]" />
                      <p className="text-sm text-muted-foreground">Cargando página {pageNumber}…</p>
                    </div>
                  }
                  error={
                    <Alert variant="destructive" className="max-w-md">
                      <AlertCircle className="h-4 w-4" />
                      <AlertTitle>Error de página</AlertTitle>
                      <AlertDescription>
                        No se pudo mostrar la página {pageNumber}.
                      </AlertDescription>
                    </Alert>
                  }
                  className="shadow-lg"
                />
                {quoteBoxes.length > 0 ? (
                  <div className="pointer-events-none absolute inset-0" data-testid="quote-boxes">
                    {quoteBoxes.map((box, index) => (
                      <div key={index} data-testid="quote-box"
                        className="absolute rounded-sm bg-yellow-300/40 outline outline-2 outline-yellow-500"
                        style={{ left: `${box.x0 * 100}%`, top: `${box.y0 * 100}%`,
                          width: `${(box.x1 - box.x0) * 100}%`, height: `${(box.y1 - box.y0) * 100}%` }} />
                    ))}
                  </div>
                ) : null}
                </div>
                {/* Render highlights on top of the PDF */}
                {highlights.length > 0 && (
                  <HighlightLayer
                    highlights={highlights}
                    activeHighlightId={activeHighlightId}
                    currentPage={pageNumber}
                    scale={scale}
                    pageDimensions={pageDimensions}
                    onHighlightClick={onHighlightClick}
                  />
                )}
              </div>
            </Document>
          )}
        </div>
      </div>
    </div>
  );
}

export default PDFViewer;
