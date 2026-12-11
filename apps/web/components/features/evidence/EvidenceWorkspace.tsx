import type { RequestedQuote } from "@/lib/pilot-review/evidence-link";
import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from "@/components/ui/resizable";
import type { ExtractedEntity } from "@/components/evidence";
import type { PdfHighlight } from "@/components/features/evidence/PdfEvidenceViewer";
import type { DocumentInfo } from "@/types/document";
import type { Alert as ProjectAlert } from "@/types/project";
import { EvidenceInspectorPanel } from "./EvidenceInspectorPanel";
import { EvidenceViewerPanel } from "./EvidenceViewerPanel";
import type { EvidencePanelTab } from "./evidence-page-utils";
import { useState, type ReactNode } from "react";
import { useIsNarrowViewport } from "@/hooks/useIsNarrowViewport";
import { env } from "@/config/env";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

interface EvidenceWorkspaceProps {
  splitView: boolean;
  selectedDocument: DocumentInfo | null;
  selectedDocumentId: string | null;
  selectedRevisionId?: string | null;
  readOnlyRevision?: boolean;
  highlights: PdfHighlight[];
  activeHighlightId: string | null;
  activePanelTab: EvidencePanelTab;
  entities: ExtractedEntity[];
  entitiesLoading: boolean;
  entitiesError: Error | null;
  alertsState: ProjectAlert[];
  alertsLoading: boolean;
  alertsError: Error | null;
  activeEntityId: string | null;
  highlightSearchQuery: string;
  filteredHighlightResults: PdfHighlight[];
  relationshipViewMode: "graph" | "3d";
  relationshipGraph: {
    entityNodes: Array<{ id: string; label: string; page: number | null }>;
    alertNodes: Array<{ id: string; label: string; severity: ProjectAlert["severity"] }>;
    linkedAlertCount: number;
  };
  relationshipExplanation: {
    summary: string;
    strongestCluster: string;
    reviewPriority: string;
    latestSignal: string;
    citations: Array<{
      clauseId: string;
      clauseCode: string;
      label: string;
      page?: number | null;
      reason: string;
    }>;
  } | null;
  evidenceTimeline: Array<{
    id: string;
    title: string;
    occurredAt: string;
    detail: string;
  }>;
  reviewerIdentityReady: boolean;
  onHighlightClick: (id: string) => void;
  onActivePanelTabChange: (tab: EvidencePanelTab) => void;
  onApproveEntity: (entityId: string, note?: string) => void | Promise<void>;
  onRejectEntity: (entityId: string, reason: string) => void | Promise<void>;
  onEntityClick: (entity: ExtractedEntity) => void;
  onSearchQueryChange: (value: string) => void;
  onSelectPanelItem: (id: string) => void;
  onRelationshipViewModeChange: (mode: "graph" | "3d") => void;
  onReviewAlert: (alertId: string, decision: "approve" | "reject") => void;
  onResolveAlert: (alertId: string) => void;
  /** Quote to open the PDF on and highlight (from a finding or an alert). */
  quote?: RequestedQuote | null;
  /**
   * Pilot mode: only the document and its highlighted quote. The extracted-data panel and the relationship
   * graph / 3D view are hidden, not removed. Defaults to NEXT_PUBLIC_C2PRO_PILOT_EVIDENCE_MINIMAL=1.
   */
  minimal?: boolean;
  /** Pilot (minimal) mode only: a list beside the viewer, e.g. "Citas de este documento". */
  sidePanel?: ReactNode;
}

export function EvidenceWorkspace({
  splitView,
  selectedDocument,
  selectedDocumentId,
  selectedRevisionId,
  readOnlyRevision = false,
  highlights,
  activeHighlightId,
  activePanelTab,
  entities,
  entitiesLoading,
  entitiesError,
  alertsState,
  alertsLoading,
  alertsError,
  activeEntityId,
  highlightSearchQuery,
  filteredHighlightResults,
  relationshipViewMode,
  relationshipGraph,
  relationshipExplanation,
  evidenceTimeline,
  reviewerIdentityReady,
  onHighlightClick,
  onActivePanelTabChange,
  onApproveEntity,
  onRejectEntity,
  onEntityClick,
  onSearchQueryChange,
  onSelectPanelItem,
  onRelationshipViewModeChange,
  onReviewAlert,
  onResolveAlert,
  quote = null,
  minimal = env.PILOT_EVIDENCE_MINIMAL,
  sidePanel = null,
}: EvidenceWorkspaceProps) {
  const narrow = useIsNarrowViewport();
  const [mobileTab, setMobileTab] = useState<"source" | "entities">("source");

  const viewer = (
    <EvidenceViewerPanel
      selectedDocument={selectedDocument}
      selectedDocumentId={selectedDocumentId}
      selectedRevisionId={selectedRevisionId}
      highlights={highlights}
      activeHighlightId={activeHighlightId}
      onHighlightClick={onHighlightClick}
      quote={quote}
      hideCitedText={minimal}
    />
  );

  const inspector = readOnlyRevision ? (
    <div
      className="m-4 rounded-lg border border-border/70 bg-muted/30 p-5 text-sm"
      data-testid="historical-evidence-read-only"
    >
      Esta es una consulta de solo lectura de una versión anterior. Las alertas,
      los datos extraídos y las acciones de aprobación de la versión actual se
      ocultan para no mezclar evidencias de versiones distintas.
    </div>
  ) : (
    <EvidenceInspectorPanel
      activePanelTab={activePanelTab}
      onActivePanelTabChange={onActivePanelTabChange}
      entities={entities}
      entitiesLoading={entitiesLoading}
      entitiesError={entitiesError}
      alertsState={alertsState}
      alertsLoading={alertsLoading}
      alertsError={alertsError}
      activeEntityId={activeEntityId}
      activeHighlightId={activeHighlightId}
      highlightSearchQuery={highlightSearchQuery}
      filteredHighlightResults={filteredHighlightResults}
      relationshipViewMode={relationshipViewMode}
      relationshipGraph={relationshipGraph}
      relationshipExplanation={relationshipExplanation}
      evidenceTimeline={evidenceTimeline}
      reviewerIdentityReady={reviewerIdentityReady}
      onApproveEntity={onApproveEntity}
      onRejectEntity={onRejectEntity}
      onEntityClick={onEntityClick}
      onSearchQueryChange={onSearchQueryChange}
      onSelectPanelItem={onSelectPanelItem}
      onRelationshipViewModeChange={onRelationshipViewModeChange}
      onReviewAlert={onReviewAlert}
      onResolveAlert={onResolveAlert}
    />
  );

  if (minimal) {
    return (
      <div className={sidePanel ? "grid min-w-0 gap-4 lg:grid-cols-[minmax(0,1fr)_20rem]" : "min-w-0"}
        data-testid="evidence-minimal-workspace">
        <div className="min-w-0">{viewer}</div>
        {sidePanel}
      </div>
    );
  }

  if (narrow) {
    // Phones: one full-width column at a time. A horizontal split would squeeze the source and the entities
    // into unreadable slivers.
    return (
      <Tabs
        value={mobileTab}
        onValueChange={(value) => setMobileTab(value as "source" | "entities")}
        className="w-full min-w-0"
        data-testid="evidence-mobile-workspace"
      >
        <TabsList className="grid w-full grid-cols-2">
          <TabsTrigger value="source" data-testid="evidence-tab-source">
            Documento
          </TabsTrigger>
          <TabsTrigger value="entities" data-testid="evidence-tab-entities">
            Datos extraídos
          </TabsTrigger>
        </TabsList>
        <TabsContent value="source" className="min-w-0 overflow-x-hidden">
          {viewer}
        </TabsContent>
        <TabsContent value="entities" className="min-w-0 overflow-x-hidden">
          {inspector}
        </TabsContent>
      </Tabs>
    );
  }

  return (
    <ResizablePanelGroup
      direction="horizontal"
      className="min-h-[calc(100vh-12rem)]"
    >
      <ResizablePanel defaultSize={splitView ? 50 : 70} minSize={30}>
        {viewer}
      </ResizablePanel>

      <ResizableHandle withHandle />

      <ResizablePanel defaultSize={splitView ? 50 : 30} minSize={20}>
        {inspector}
      </ResizablePanel>
    </ResizablePanelGroup>
  );
}
