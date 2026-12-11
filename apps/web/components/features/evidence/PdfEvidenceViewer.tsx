/**
 * Test Suite ID: S3-01
 * Roadmap Reference: S3-01 PDF renderer (lazy) + clause highlighting
 */
"use client";

import type { RequestedQuote } from "@/lib/pilot-review/evidence-link";
import { useEffect, useMemo, useRef, useState } from "react";
import { env } from "@/config/env";
import { resolveHighlightStyle } from "@/components/features/evidence/highlight-style";
import { createWatermarkToken } from "@/components/features/evidence/watermark-token";
import { sanitizeWatermarkPayload } from "@/components/features/evidence/watermark-sanitize";
import { EvidenceWatermarkOverlay } from "@/components/features/evidence/EvidenceWatermarkOverlay";
import { PDFViewer } from "@/components/evidence/pdf/PDFViewer";

export interface PdfHighlight {
  id: string;
  clauseId: string;
  page: number;
  text: string;
  severity: "critical" | "high" | "medium" | "low";
}

interface PdfEvidenceViewerProps {
  fileUrl: string;
  highlights: PdfHighlight[];
  activeHighlightId: string | null;
  onHighlightClick: (id: string) => void;
  /** A finding's or alert's quote: the viewer opens on its page and highlights it in the page text. */
  quote?: RequestedQuote | null;
  /** Pilot mode: do not list the raw clause chunks ("Texto citado del documento") with their ids under the PDF. */
  hideCitedText?: boolean;
}

const WATERMARK_STORAGE_KEY = "s3-03-watermark-state";

function readStoredDemoWatermark() {
  if (typeof window === "undefined") {
    return null;
  }

  const stored = window.sessionStorage.getItem(WATERMARK_STORAGE_KEY);
  if (!stored) {
    return null;
  }

  try {
    const parsed = JSON.parse(stored) as Record<string, unknown>;
    const safeStored = sanitizeWatermarkPayload(parsed);
    return safeStored.pseudonymId ? safeStored : null;
  } catch {
    return null;
  }
}

export function PdfEvidenceViewer({
  fileUrl,
  highlights,
  activeHighlightId,
  onHighlightClick,
  quote = null,
  hideCitedText = false,
}: PdfEvidenceViewerProps) {
  const [isPdfReady, setIsPdfReady] = useState(false);
  const [activeId, setActiveId] = useState<string | null>(activeHighlightId);
  const [statePage, setStatePage] = useState(quote?.page ?? 1);
  const lastExternalCitationRef = useRef<string | null>(null);
  const [currentFileUrl, setCurrentFileUrl] = useState(fileUrl);
  const [currentHighlights, setCurrentHighlights] =
    useState<PdfHighlight[]>(highlights);

  // Keep the PDF source independent of the rotating bearer token. Real
  // download endpoints use a viewer-scoped, authenticated local resource.
  const isDemo = env.APP_MODE === "demo";
  const requiresAuthenticatedDownload =
    /\/documents\/[^/]+\/download(?:\?|$)/.test(currentFileUrl);

  const [watermark] = useState(() => {
    const stored = isDemo ? readStoredDemoWatermark() : null;
    if (stored) return stored;
    
    return sanitizeWatermarkPayload({
      pseudonymId: createWatermarkToken({
        tenantId: isDemo ? "tenant-demo" : "tenant-prod",
        userSeed: "session-user",
        sessionNonce: "evidence-viewer",
      }),
      environment: isDemo ? "local" : "production",
      timestampIso: new Date().toISOString(),
    });
  });

  useEffect(() => {
    const timer = setTimeout(() => setIsPdfReady(true), 0);
    return () => clearTimeout(timer);
  }, []);

   useEffect(() => {
    if (fileUrl !== currentFileUrl) {
      setCurrentFileUrl(fileUrl);
      setStatePage(quote?.page ?? 1);
      setActiveId(null);
      lastExternalCitationRef.current = null;
      setCurrentHighlights(highlights);
    }
  }, [fileUrl, highlights]);

  // Another citation of the SAME document (the PDF stays loaded and is not refetched): open its page.
  const quotePage = quote?.page ?? null;
  const quoteKey = quote ? `${quote.page ?? ""}|${quote.text}` : null;
  useEffect(() => {
    if (quoteKey !== null && quotePage !== null) setStatePage(quotePage);
  }, [quoteKey, quotePage]);

  useEffect(() => {
    if (typeof window !== "undefined") {
      if (isDemo && watermark.pseudonymId) {
        window.sessionStorage.setItem(
          WATERMARK_STORAGE_KEY,
          JSON.stringify(watermark),
        );
      } else {
        window.sessionStorage.removeItem(WATERMARK_STORAGE_KEY);
      }
    }
  }, [isDemo, watermark]);

  const activeHighlights = useMemo(() => {
    // Production citations may arrive after the PDF mounts or change while
    // the revision URL remains identical. Use the latest parent evidence for
    // the exact URL; retain the local list only for the demo-only document B
    // switch. Never display stale citations from a previous prop snapshot.
    const evidenceForFile =
      currentFileUrl === fileUrl ? highlights : currentHighlights;
    if (evidenceForFile.length > 0) {
      return evidenceForFile;
    }
    // Only allow demo fallback in demo mode
    if (isDemo && currentFileUrl.includes("doc-b")) {
      return [
        {
          id: "hb",
          clauseId: "b-1",
          page: 1,
          text: "B",
          severity: "high" as const,
        },
      ];
    }
    return [];
  }, [currentFileUrl, currentHighlights, fileUrl, highlights, isDemo]);

  // A source deep link may be pinned to a PDF page other than page 1.
  // Resolve ONLY a source highlight belonging to this exact file's current
  // evidence list. Do not infer a page from unknown/document-fallback links.
  // PDFViewer tracks changes to initialPage and navigates its rendered Page.
  useEffect(() => {
    if (currentFileUrl !== fileUrl) return;
    const cited = activeHighlightId
      ? highlights.find((item) => item.id === activeHighlightId)
      : undefined;
    if (!cited || !Number.isSafeInteger(cited.page) || cited.page < 1) {
      // Only clear a PRIOR external deep-link selection. Do not clear an
      // internally clicked clause when the parent has never supplied an
      // activeHighlightId (S3-01 clickable alert regression).
      if (lastExternalCitationRef.current !== null) {
        lastExternalCitationRef.current = null;
        setActiveId(null);
        setStatePage(1);
      }
      return;
    }
    lastExternalCitationRef.current = cited.id;
    setActiveId(cited.id);
    setStatePage(cited.page);
  }, [activeHighlightId, currentFileUrl, fileUrl, highlights]);

  // A locally clicked citation (no parent activeHighlightId) must not outlive
  // its evidence: when the same revision URL's highlights are replaced or
  // cleared without it, drop the selection and its page. A citation that is
  // still present keeps its selection, and a resolvable parent citation is
  // owned by the deep-link effect above.
  useEffect(() => {
    if (currentFileUrl !== fileUrl || activeId === null) return;
    const ids = new Set(highlights.map((item) => item.id));
    if (ids.has(activeId)) return;
    if (activeHighlightId !== null && ids.has(activeHighlightId)) return;
    setActiveId(null);
    setStatePage(1);
  }, [activeHighlightId, activeId, currentFileUrl, fileUrl, highlights]);

  const handleEvidenceClick = (clauseId: string) => {
    const match = activeHighlights.find((item) => item.clauseId === clauseId);
    if (!match) return;
    setActiveId(match.id);
    setStatePage(match.page);
    onHighlightClick(match.id);
  };

  const handleSwitchDocument = () => {
    setCurrentFileUrl("/contracts/doc-b.pdf");
    setStatePage(1);
    setActiveId("hb");
    setCurrentHighlights([
      {
        id: "hb",
        clauseId: "b-1",
        page: 1,
        text: "B",
        severity: "high",
      },
    ]);
  };

  // Fail-closed validation for production mode
  const isMissingFile = !fileUrl || fileUrl === "";

  if (isMissingFile && !isDemo) {
    return (
      <div className="flex h-64 flex-col items-center justify-center rounded-lg border-2 border-dashed border-destructive/20 bg-destructive/5 p-8 text-center">
        <div className="mb-2 text-lg font-semibold text-destructive">
          Evidencia no encontrada
        </div>
        <p className="text-sm text-muted-foreground">
          No se pudo recuperar la evidencia del documento solicitado. Comprueba que
          el documento existe y que tienes permiso para verlo.
        </p>
      </div>
    );
  }

  return (
    <section aria-label="Visor del documento" className="text-primary-text">
      {/* The watermark is an absolutely positioned layer clipped to the PDF
          area: it must never flow into the document header. */}
      <div className="relative overflow-hidden">
        <EvidenceWatermarkOverlay watermark={watermark} />
        {!isPdfReady ? <p>Cargando el visor del documento…</p> : null}
        {isPdfReady && (isDemo || currentFileUrl === fileUrl) ? (
          <PDFViewer
            key={currentFileUrl}
            file={currentFileUrl}
            requiresAuthenticatedDownload={requiresAuthenticatedDownload}
            initialPage={statePage}
            activeHighlightId={null}
            highlights={[]}
            quoteHighlight={quote}
            onPageChange={setStatePage}
            className="h-[70vh]"
          />
        ) : null}
      </div>

      {/* These are synthetic walkthrough actions, NEVER real document evidence. */}
      {isDemo ? (
        <>
          <button type="button" onClick={() => handleEvidenceClick("c-101")}>
            View Evidence c-101
          </button>
          <button type="button" onClick={handleSwitchDocument}>
            Document B
          </button>
        </>
      ) : null}

      <div data-testid="pdf-page-state" className="sr-only">
        Page: {statePage}
      </div>
      {activeHighlights.length > 0 && !hideCitedText ? (
        <div className="border-t p-4">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Texto citado del documento
          </h3>
          <div data-testid="highlight-list" className="flex flex-col gap-2">
            {activeHighlights.map((highlight) => (
              <div key={highlight.id} className="flex min-w-0 items-start gap-2">
                <button
                  type="button"
                  data-testid={`highlight-${highlight.id}`}
                  data-active={String(activeId === highlight.id)}
                  title={highlight.text}
                  className={`${
                    resolveHighlightStyle({
                      severity: highlight.severity,
                      validationStatus: "pending",
                      isActive: activeId === highlight.id,
                    }).className
                  } min-w-0 flex-1 rounded-md border px-3 py-2 text-left text-sm [overflow-wrap:anywhere] line-clamp-2`}
                  onClick={() => {
                    setActiveId(highlight.id);
                    setStatePage(highlight.page);
                    onHighlightClick(highlight.id);
                  }}
                >
                  {highlight.text}
                </button>
                <span className="shrink-0 whitespace-nowrap pt-2 text-xs text-muted-foreground">
                  {highlight.clauseId} · pág. {highlight.page}
                </span>
              </div>
            ))}
          </div>
        </div>
      ) : (
        <div data-testid="highlight-list" className="sr-only" />
      )}
    </section>
  );
}
