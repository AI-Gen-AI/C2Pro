"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useUser } from "@clerk/nextjs";
import { useParams, useSearchParams } from "next/navigation";
import Link from "next/link";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { type ExtractedEntity } from "@/components/evidence";
import { EvidenceActionDialog } from "@/components/features/evidence/EvidenceActionDialog";
import { EvidenceDocumentsCard } from "@/components/features/evidence/EvidenceDocumentsCard";
import { EvidenceHeader } from "@/components/features/evidence/EvidenceHeader";
import { StructuredSourceRowPanel } from "@/components/features/evidence/StructuredSourceRowPanel";
import { EvidenceRevisionHistoryPanel } from "@/components/features/evidence/EvidenceRevisionHistoryPanel";
import { EvidenceTemplateDialog } from "@/components/features/evidence/EvidenceTemplateDialog";
import { EvidenceWorkspace } from "@/components/features/evidence/EvidenceWorkspace";
import { type PdfHighlight } from "@/components/features/evidence/PdfEvidenceViewer";
import {
  resolveEvidenceAddress,
  sourceEvidenceClausesFromDocumentDetail,
  type EvidenceTargetType,
} from "@/components/features/evidence/evidence-addressability";
import {
  EVIDENCE_TEMPLATES,
  downloadBlob,
  escapeXml,
  extractAlertEvidenceLocation,
  mapAlertSeverityToPdfSeverity,
  mapEntityTypeToApprovalResourceType,
  mapHighlightColorToSeverity,
  normalizeConfidence,
  normalizeEntityType,
  sanitizeFilename,
  technicalSourcePresentation,
  type EvidencePanelTab,
  type PendingEvidenceAction,
} from "@/components/features/evidence/evidence-page-utils";
import { TechnicalDetail } from "@/components/ui/technical-detail";
import {
  alertStatusLabelEs,
  entityTypeLabel,
  friendlyError,
  severityLabelEs,
  validationStatusLabel,
} from "@/lib/ui/user-messages";
import { DocumentQuotesList } from "@/components/features/pilot/DocumentQuotesList";
import { readEvidenceTarget } from "@/lib/pilot-review/evidence-link";
import { usePilotFindings } from "@/lib/pilot-review/use-pilot-findings";
import { AiNotice } from "@/components/features/pilot/AiNotice";
import { useSelectiveRun } from "@/lib/pilot-review/use-selective-run";
import { useDeadlineEvidence } from "@/lib/alerts/deadline-evidence";
import { QUOTE_UNAVAILABLE_MESSAGE, useRequestedQuote } from "@/lib/pilot-review/use-requested-quote";
import { useDocumentAlerts } from "@/hooks/useDocumentAlerts";
import { useDocumentEntities } from "@/hooks/useDocumentEntities";
import { useDocumentHistory } from "@/hooks/useDocumentHistory";
import { useDocumentRelationshipExplanation } from "@/hooks/useDocumentRelationshipExplanation";
import { useProject } from "@/hooks/useProject";
import { useProjectDocuments } from "@/hooks/useProjectDocuments";
import { useReviewResourceApiV1ApprovalsResourceTypeResourceIdPatch } from "@/lib/api/generated/approvals/approvals";
import {
  useResolveAlertApiV1AlertsAlertIdResolvePost,
  useReviewAlertApiV1AlertsAlertIdReviewPost,
} from "@/lib/api/generated/alerts/alerts";
import { useGetDocumentEndpointApiV1DocumentsDocumentIdGet } from "@/lib/api/generated/documents/documents";
import type { AlertResponse as BackendAlertResponse } from "@/types/backend";

function semanticTargetType(entityType: string): EvidenceTargetType {
  switch (entityType.toLowerCase()) {
    case "stakeholder":
      return "STAKEHOLDER";
    case "raci":
      return "RACI";
    case "wbs":
      return "WBS";
    case "clause":
      return "CLAUSE";
    case "change":
      return "CHANGE";
    default:
      return "OTHER";
  }
}

type SourceLinkNoticeKind =
  | "revision"
  | "document"
  | "highlight"
  | "source-clause"
  | "fallback"
  | null;

function selectSourceLinkNotice({
  revisionUnavailable,
  documentUnavailable,
  highlightUnavailable,
  hasSourceClause,
  documentFallback,
}: {
  revisionUnavailable: boolean;
  documentUnavailable: boolean;
  highlightUnavailable: boolean;
  hasSourceClause: boolean;
  documentFallback: boolean;
}): SourceLinkNoticeKind {
  if (revisionUnavailable) return "revision";
  if (documentUnavailable) return "document";
  if (highlightUnavailable) return "highlight";
  if (hasSourceClause) return "source-clause";
  if (documentFallback) return "fallback";
  return null;
}

export default function EvidencePage() {
  const { id } = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const requestedDocumentId = searchParams.get("documentId");
  const requestedHighlightId = searchParams.get("highlightId");
  const requestedRevisionId = searchParams.get("revisionId");
  const requestedDeadlineId = searchParams.get("deadline");
  // S4: a Budget row / Schedule activity reference (exact locator + the SHA-256 the finding was raised on).
  const requestedLocator = searchParams.get("locator");
  const requestedExpectedHash = searchParams.get("expectedHash");
  // Return path is constructed locally from the authenticated project scope,
  // never from a user-supplied full URL (no open redirects or cross-project jump).
  const returnReviewItemId = searchParams.get("returnReviewItemId");
  // A finding or an alert opens the PDF on its page with the quote highlighted (page + quote in the link).
  const evidenceTarget = useMemo(() => requestedDeadlineId ? null : readEvidenceTarget(searchParams), [searchParams, requestedDeadlineId]);
  const findingEvidence = useRequestedQuote(id, evidenceTarget);
  const deadlineEvidence = useDeadlineEvidence(id, requestedDeadlineId ? {
    deadlineId: requestedDeadlineId, documentId: requestedDocumentId,
    revisionId: requestedRevisionId, clauseId: requestedHighlightId,
  } : null);
  const { quote: requestedQuote, unavailable: requestedQuoteUnavailable } = requestedDeadlineId ? deadlineEvidence : findingEvidence;
  // Health links cite the persisted source clause, not a semantic/alert alias.
  const requestedFromHealth = searchParams.get("origin") === "health";
  const revisionReadOnly = Boolean(requestedRevisionId);
  const { isLoaded: isUserLoaded, user } = useUser();
  const reviewerName = user?.primaryEmailAddress?.emailAddress ?? user?.id;
  const reviewerIdentityReady = isUserLoaded && Boolean(reviewerName);
  const { data: project } = useProject(id);
  const projectName = project?.name?.trim() || id;

  const [splitView, setSplitView] = useState(false);
  const [selectedDocumentId, setSelectedDocumentId] = useState<string | null>(
    null,
  );
  const [activeEntityId, setActiveEntityId] = useState<string | null>(null);
  const [activePanelTab, setActivePanelTab] =
    useState<EvidencePanelTab>("entities");
  const [highlightSearchQuery, setHighlightSearchQuery] = useState("");
  const [isTemplateOpen, setIsTemplateOpen] = useState(false);
  const [selectedTemplateId, setSelectedTemplateId] = useState<string>(
    EVIDENCE_TEMPLATES[0]?.id ?? "",
  );
  const [relationshipViewMode, setRelationshipViewMode] = useState<
    "graph" | "3d"
  >("graph");
  const [pendingAction, setPendingAction] =
    useState<PendingEvidenceAction | null>(null);
  const [validationNote, setValidationNote] = useState("");

  const {
    documents,
    loading: documentsLoading,
    error: documentsError,
    refetch: refetchDocuments,
  } = useProjectDocuments(id);

  useEffect(() => {
    if (documents.length === 0) {
      setSelectedDocumentId(null);
      return;
    }

    if (requestedDocumentId) {
      // A deep link names its document. If that document is not in this project, nothing else
      // is opened in its place: showing another document's evidence would be a wrong answer.
      setSelectedDocumentId(
        documents.some((doc) => doc.id === requestedDocumentId) ? requestedDocumentId : null,
      );
      return;
    }

    if (
      !selectedDocumentId ||
      !documents.some((doc) => doc.id === selectedDocumentId)
    ) {
      setSelectedDocumentId(documents[0]?.id ?? null);
    }
  }, [documents, requestedDocumentId, selectedDocumentId]);

  // Pilot (B1 run): the Evidencia is the PDF plus the quotes the findings rest on; no extraction/graph/3D panels.
  const { selective: pilotEvidence } = useSelectiveRun(id);
  const pilotFindings = usePilotFindings(id, { documentId: selectedDocumentId });

  const selectedDocument = useMemo(
    () => documents.find((doc) => doc.id === selectedDocumentId) ?? null,
    [documents, selectedDocumentId],
  );

  const {
    entities: apiEntities,
    highlights: entityHighlights,
    loading: entitiesLoading,
    error: entitiesError,
    refetch: refetchEntities,
  } = useDocumentEntities(revisionReadOnly ? null : selectedDocumentId);
  const {
    alerts,
    loading: alertsLoading,
    error: alertsError,
    refetch: refetchAlerts,
  } = useDocumentAlerts(revisionReadOnly ? null : selectedDocumentId);
  const {
    items: evidenceTimeline,
  } = useDocumentHistory(revisionReadOnly ? null : selectedDocumentId);
  const {
    explanation: relationshipExplanation,
  } = useDocumentRelationshipExplanation(revisionReadOnly ? null : selectedDocumentId);
  const shouldResolveRequestedDocumentDetail = Boolean(
    selectedDocumentId &&
      requestedDocumentId === selectedDocumentId &&
      (requestedHighlightId || requestedRevisionId),
  );
  const {
    data: documentDetail,
    isLoading: documentDetailLoading,
  } = useGetDocumentEndpointApiV1DocumentsDocumentIdGet(
    selectedDocumentId ?? "",
    requestedRevisionId ? { revision_id: requestedRevisionId } : undefined,
    { query: { enabled: shouldResolveRequestedDocumentDetail } },
  );
  const [alertsState, setAlertsState] = useState(alerts);
  const [actionError, setActionError] = useState<string | null>(null);
  const reviewResource = useReviewResourceApiV1ApprovalsResourceTypeResourceIdPatch();
  const reviewProjectAlert = useReviewAlertApiV1AlertsAlertIdReviewPost();
  const resolveProjectAlert = useResolveAlertApiV1AlertsAlertIdResolvePost();

  const sourceClauses = useMemo(() => {
    // The cited document must be the fetched one and belong to this project.
    // A stale or mismatched detail response must never lend a clause to another source.
    if (!documentDetail || documentDetail.id !== selectedDocumentId ||
        (documentDetail.project_id && documentDetail.project_id !== id)) {
      return [];
    }
    return sourceEvidenceClausesFromDocumentDetail(documentDetail.clauses);
  }, [documentDetail, id, selectedDocumentId]);
  // The generated document-detail type does not guarantee an immutable
  // PDF revision identity yet. An absent/incorrect server binding must
  // block a revision-pinned link rather than display today's PDF as history.
  const documentRevisionId =
    typeof (documentDetail as unknown as Record<string, unknown> | undefined)?.revision_id === "string"
      ? String((documentDetail as unknown as Record<string, unknown>).revision_id)
      : null;
  // Block pinned PDF navigation from the first render through the entire
  // asynchronous revision check. Never fetch the unpinned current PDF.
  const requestedRevisionUnavailable = Boolean(
    requestedRevisionId &&
    selectedDocumentId === requestedDocumentId &&
    (
      documentDetailLoading ||
      documentRevisionId !== requestedRevisionId ||
      documentDetail?.id !== selectedDocumentId ||
      documentDetail?.project_id !== id
    ),
  );
  const semanticEvidenceTargets = useMemo(
    () => [
      ...apiEntities.map((entity) => ({
        id: entity.id,
        label: entity.text,
        type: semanticTargetType(entity.type),
      })),
      ...alertsState.map((alert) => ({
        id: alert.id,
        label: alert.title,
        type: "ALERT" as const,
      })),
    ],
    [alertsState, apiEntities],
  );
  const requestedHighlightKey =
    requestedDocumentId && requestedHighlightId
      ? `${requestedDocumentId}:${requestedRevisionId ?? "current"}:${requestedHighlightId}`
      : null;
  const requestedEvidenceResolution = useMemo(() => {
    if (
      !requestedHighlightId ||
      selectedDocumentId !== requestedDocumentId
    ) {
      return null;
    }

    return resolveEvidenceAddress({
      evidenceId: requestedHighlightId,
      semanticTargets: semanticEvidenceTargets,
      sourceClauses,
      preferSourceClause: requestedFromHealth,
      revisionId: requestedRevisionId,
      documentRevisionId,
    });
  }, [
    requestedDocumentId,
    requestedHighlightId,
    requestedRevisionId,
    requestedFromHealth,
    documentRevisionId,
    selectedDocumentId,
    semanticEvidenceTargets,
    sourceClauses,
  ]);

  const highlights = useMemo<PdfHighlight[]>(() => {
    const mappedEntityHighlights: PdfHighlight[] = entityHighlights.map(
      (highlight) => {
        const entity = apiEntities.find(
          (item) => item.id === highlight.entityId,
        );

        return {
          id: highlight.id,
          clauseId: highlight.entityId,
          page: highlight.page,
          text: highlight.label ?? entity?.text ?? highlight.entityId,
          severity: mapHighlightColorToSeverity(highlight.color),
        };
      },
    );

    const alertHighlights: PdfHighlight[] = alertsState.flatMap((alert) => {
      const evidence = extractAlertEvidenceLocation(alert);
      if (!evidence) {
        return [];
      }

      return [
        {
          id: `highlight-${alert.id}`,
          clauseId: alert.id,
          page: evidence.page_number,
          text: alert.title,
          severity: mapAlertSeverityToPdfSeverity(alert.severity),
        },
      ];
    });

    const sourceClauseHighlight =
      requestedEvidenceResolution?.kind === "raw-clause" &&
      requestedEvidenceResolution.target.page !== null
        ? [
            {
              id: `source-clause-${requestedEvidenceResolution.target.id}`,
              clauseId: requestedEvidenceResolution.target.id,
              page: requestedEvidenceResolution.target.page,
              text: requestedEvidenceResolution.target.label,
              severity: "low" as const,
            },
          ]
        : [];

    // A revision-pinned PDF must never receive current entity/alert overlays.
    // Only the clause verified against the requested revision is addressable.
    return revisionReadOnly
      ? sourceClauseHighlight
      : [...mappedEntityHighlights, ...alertHighlights, ...sourceClauseHighlight];
  }, [
    apiEntities,
    entityHighlights,
    alertsState,
    requestedEvidenceResolution,
    revisionReadOnly,
  ]);

  const activeHighlightId = useMemo(() => {
    if (!activeEntityId) {
      return null;
    }

    const entityHighlight = highlights.find(
      (highlight) => highlight.clauseId === activeEntityId,
    );

    return entityHighlight?.id ?? activeEntityId;
  }, [activeEntityId, highlights]);

  const filteredHighlightResults = useMemo(() => {
    const query = highlightSearchQuery.trim().toLowerCase();
    if (!query) {
      return highlights;
    }

    return highlights.filter((highlight) => {
      return (
        highlight.text.toLowerCase().includes(query) ||
        highlight.clauseId.toLowerCase().includes(query) ||
        highlight.id.toLowerCase().includes(query)
      );
    });
  }, [highlightSearchQuery, highlights]);

  const mappedEntities = useMemo<ExtractedEntity[]>(
    () =>
      (revisionReadOnly ? [] : apiEntities).map((entity) => ({
        id: entity.id,
        type: normalizeEntityType(entity.type),
        text: entity.text,
        approvalResourceType: mapEntityTypeToApprovalResourceType(entity.type),
        confidence: normalizeConfidence(entity.confidence),
        page: entity.page,
        ...technicalSourcePresentation(entity.metadata),
        validationStatus: "pending",
      })),
    [apiEntities, revisionReadOnly],
  );
  const relationshipGraph = useMemo(() => {
    return {
      entityNodes: mappedEntities.map((entity) => ({
        id: entity.id,
        label: entity.text,
        page: entity.page,
      })),
      alertNodes: alertsState.map((alert) => ({
        id: alert.id,
        label: alert.title,
        severity: alert.severity,
      })),
      linkedAlertCount: alertsState.length,
    };
  }, [alertsState, mappedEntities]);
  const selectedTemplate =
    EVIDENCE_TEMPLATES.find((template) => template.id === selectedTemplateId) ??
    EVIDENCE_TEMPLATES[0];
  const [entities, setEntities] = useState<ExtractedEntity[]>([]);

  useEffect(() => {
    setEntities(mappedEntities);
  }, [mappedEntities]);

  useEffect(() => {
    setAlertsState(alerts);
  }, [alerts]);

  const syncPanelSelection = useCallback(
    (targetId: string) => {
      setActiveEntityId(targetId);
      if (alertsState.some((alert) => alert.id === targetId)) {
        setActivePanelTab("alerts");
        return;
      }

      if (entities.some((entity) => entity.id === targetId)) {
        setActivePanelTab("entities");
      }
    },
    [alertsState, entities],
  );

  // Health → Evidence: activate the linked target once semantic and source evidence load.
  const [appliedHighlightKey, setAppliedHighlightKey] = useState<string | null>(null);
  useEffect(() => {
    if (!requestedHighlightKey || appliedHighlightKey === requestedHighlightKey) return;
    if (
      selectedDocumentId !== requestedDocumentId ||
      entitiesLoading ||
      alertsLoading ||
      documentDetailLoading
    ) {
      return;
    }
    if (requestedEvidenceResolution?.kind === "semantic" && requestedHighlightId) {
      syncPanelSelection(requestedHighlightId);
      setAppliedHighlightKey(requestedHighlightKey);
    } else if (requestedEvidenceResolution?.kind === "raw-clause") {
      setActiveEntityId(requestedEvidenceResolution.target.id);
      setActivePanelTab("search");
      setAppliedHighlightKey(requestedHighlightKey);
    } else if (requestedEvidenceResolution?.kind === "document-fallback") {
      setActiveEntityId(null);
      setAppliedHighlightKey(requestedHighlightKey);
    }
  }, [
    appliedHighlightKey,
    alertsLoading,
    documentDetailLoading,
    entitiesLoading,
    requestedDocumentId,
    requestedHighlightId,
    requestedHighlightKey,
    requestedEvidenceResolution,
    selectedDocumentId,
    syncPanelSelection,
  ]);

  const requestedDocumentUnavailable =
    Boolean(requestedDocumentId) &&
    !documentsLoading &&
    !documents.some((doc) => doc.id === requestedDocumentId);
  const requestedHighlightUnavailable =
    Boolean(requestedHighlightKey) &&
    !requestedDocumentUnavailable &&
    selectedDocumentId === requestedDocumentId &&
    !entitiesLoading &&
    !alertsLoading &&
    !documentDetailLoading &&
    requestedEvidenceResolution?.kind === "unresolved";
  const requestedSourceClause =
    requestedEvidenceResolution?.kind === "raw-clause"
      ? requestedEvidenceResolution.target
      : null;
  const requestedDocumentFallback =
    requestedEvidenceResolution?.kind === "document-fallback"
      ? requestedEvidenceResolution.target
      : null;
  const exactSourceClause = requestedSourceClause ?? requestedDocumentFallback;

  // One authoritative decision flow (the card's single confirmation). It resolves only after the server answered
  // and shows the status the SERVER reports; every failure throws so the dialog stays open with the reason.
  const persistEntityDecision = useCallback(
    async (
      entityId: string,
      status: "APPROVED" | "REJECTED",
      comment: string | null,
    ) => {
      const entity = entities.find((item) => item.id === entityId);
      if (!entity) {
        throw new Error("Este elemento ya no está en la lista. No se ha cambiado nada.");
      }
      if (!entity.approvalResourceType) {
        // Defensive: unsupported types render no actions, so this must never look like a success.
        throw new Error(
          `Los elementos de tipo «${entity.type}» no tienen aprobación individual. No se ha guardado nada.`,
        );
      }

      setActionError(null);
      let confirmed: { status?: string } | undefined;
      try {
        confirmed = (await reviewResource.mutateAsync({
          resourceType: entity.approvalResourceType,
          resourceId: entityId,
          data: { status, correction_data: undefined, feedback_comment: comment },
        })) as { status?: string } | undefined;
      } catch {
        throw new Error("No se pudo guardar la decisión. No se ha cambiado nada; inténtalo de nuevo.");
      }

      // Trust the persisted record the server returned, not the click.
      const serverStatus = String(confirmed?.status ?? "").toUpperCase();
      if (serverStatus !== status) {
        throw new Error(
          `El servidor respondió «${serverStatus || "sin estado"}» en lugar de «${status}». La decisión no se ha registrado.`,
        );
      }
      setEntities((prev) =>
        prev.map((item) =>
          item.id === entityId
            ? {
                ...item,
                validationStatus: status === "APPROVED" ? "approved" : "rejected",
                validated: status === "APPROVED",
                rejectionReason: status === "REJECTED" ? (comment ?? undefined) : undefined,
              }
            : item,
        ),
      );
    },
    [entities, reviewResource],
  );

  const handleApproveEntity = useCallback(
    (entityId: string, note?: string) =>
      persistEntityDecision(entityId, "APPROVED", note?.trim() || null),
    [persistEntityDecision],
  );

  const handleRejectEntity = useCallback(
    (entityId: string, reason: string) => persistEntityDecision(entityId, "REJECTED", reason),
    [persistEntityDecision],
  );

  const handleEntityClick = useCallback(
    (entity: ExtractedEntity) => {
      syncPanelSelection(entity.id);
    },
    [syncPanelSelection],
  );

  const handleHighlightClick = useCallback(
    (id: string) => {
      const mappedHighlight = highlights.find((highlight) => highlight.id === id);
      syncPanelSelection(mappedHighlight?.clauseId ?? id);
    },
    [highlights, syncPanelSelection],
  );

  const handleRefresh = useCallback(async () => {
    await Promise.all([refetchDocuments(), refetchEntities(), refetchAlerts()]);
  }, [refetchDocuments, refetchEntities, refetchAlerts]);

  const handleRefreshClick = useCallback(() => {
    setActionError(null);
    handleRefresh().catch(() => {
      setActionError("No se pudo actualizar la evidencia.");
    });
  }, [handleRefresh]);

  const handleReviewAlert = useCallback(
    async (alertId: string, decision: "approve" | "reject") => {
      setActionError(null);
      const updatedAlert = await reviewProjectAlert.mutateAsync({
        alertId,
        data: {
          decision,
          comment: "",
        },
      });
      setAlertsState((prev) =>
        prev.map((alert) =>
          alert.id === alertId
            ? (updatedAlert as unknown as BackendAlertResponse)
            : alert,
        ),
      );
    },
    [reviewProjectAlert],
  );

  const handleResolveAlert = useCallback(async (alertId: string) => {
    if (!reviewerName) {
      return;
    }

    setActionError(null);
    const updatedAlert = await resolveProjectAlert.mutateAsync({
      alertId,
      data: {
        resolution: "Resuelta desde el visor de evidencia",
        root_cause: "other",
      },
    });
    setAlertsState((prev) =>
      prev.map((alert) =>
        alert.id === alertId
          ? (updatedAlert as unknown as BackendAlertResponse)
          : alert,
      ),
    );
  }, [resolveProjectAlert, reviewerName]);

  const handleResolveAlertClick = useCallback(
    (alertId: string) => {
      handleResolveAlert(alertId).catch(() => {
        setActionError("No se pudo resolver la alerta.");
      });
    },
    [handleResolveAlert],
  );

  const requestReviewAlert = useCallback(
    (alertId: string, decision: "approve" | "reject") => {
      const alert = alertsState.find((item) => item.id === alertId);
      if (!alert) {
        return;
      }

      setPendingAction({
        kind: "alert-review",
        alertId,
        label: alert.id,
        decision,
      });
    },
    [alertsState],
  );

  const confirmPendingAction = useCallback(async () => {
    if (!pendingAction || pendingAction.kind !== "alert-review") {
      return;
    }

    await handleReviewAlert(pendingAction.alertId, pendingAction.decision);

    setPendingAction(null);
    setValidationNote("");
  }, [handleReviewAlert, pendingAction]);

  const handleConfirmPendingActionClick = useCallback(() => {
    confirmPendingAction().catch(() => {
      setActionError("No se pudo completar la acción.");
    });
  }, [confirmPendingAction]);

  const requiresValidationNote = useMemo(
    () =>
      pendingAction?.kind === "entity-approve" &&
      (pendingAction.confidence === null || pendingAction.confidence < 90),
    [pendingAction],
  );

  const pendingActionDescription = useMemo(() => {
    if (!pendingAction) {
      return "";
    }

    if (pendingAction.kind === "entity-approve") {
      return `Vas a aprobar ${pendingAction.label}.`;
    }

    if (pendingAction.kind === "entity-reject") {
      return `Vas a rechazar ${pendingAction.label}.`;
    }

    return pendingAction.decision === "approve"
      ? `Vas a aprobar ${pendingAction.label}.`
      : `Vas a rechazar ${pendingAction.label}.`;
  }, [pendingAction]);

  const handleExportJson = useCallback(() => {
    if (!selectedDocument) {
      return;
    }

    downloadBlob(
      `${sanitizeFilename(selectedDocument.name)}_evidence.json`,
      JSON.stringify(
        {
          projectId: id,
          documentId: selectedDocument.id,
          documentName: selectedDocument.name,
          exportedAt: new Date().toISOString(),
          entities,
          alerts: alertsState,
          highlights,
        },
        null,
        2,
      ),
      "application/json",
    );
  }, [alertsState, entities, highlights, id, selectedDocument]);

  const handleExportCsv = useCallback(() => {
    if (!selectedDocument) {
      return;
    }

    const rows = [
      ["Type", "Id", "Label", "Page", "Status"],
      ...entities.map((entity) => [
        "entity",
        entity.id,
        entity.text,
        String(entity.page ?? ""),
        entity.approvalResourceType ? (validationStatusLabel(entity.validationStatus)) : "inspection_only",
      ]),
      ...alertsState.map((alert) => [
        "alert",
        alert.id,
        alert.title,
        String(extractAlertEvidenceLocation(alert)?.page_number ?? ""),
        String(alert.status ?? ""),
      ]),
    ];
    const csv = rows
      .map((row) =>
        row
          .map((value) => {
            if (value.includes(",") || value.includes('"') || value.includes("\n")) {
              return `"${value.replace(/"/g, '""')}"`;
            }
            return value;
          })
          .join(","),
      )
      .join("\n");

    downloadBlob(
      `${sanitizeFilename(selectedDocument.name)}_evidence.csv`,
      csv,
      "text/csv;charset=utf-8;",
    );
  }, [alertsState, entities, selectedDocument]);

  const handleExportPdf = useCallback(() => {
    if (!selectedDocument) {
      return;
    }

    const popup = window.open("", "_blank", "noopener,noreferrer,width=960,height=720");
    if (!popup) {
      return;
    }

    const entityRows = entities
      .map(
        (entity) =>
          `<tr><td>${escapeXml(entityTypeLabel(entity.type))}</td><td>${escapeXml(
            entity.text,
          )}</td><td>${entity.page ?? ""}</td><td>${escapeXml(
            validationStatusLabel(entity.validationStatus),
          )}</td></tr>`,
      )
      .join("");
    const alertRows = alertsState
      .map(
        (alert) =>
          `<tr><td>${escapeXml(alert.title)}</td><td>${escapeXml(
            severityLabelEs(String(alert.severity)),
          )}</td><td>${escapeXml(alertStatusLabelEs(String(alert.status)))}</td></tr>`,
      )
      .join("");

    popup.document.write(`<!DOCTYPE html>
<html lang="es">
  <head>
    <title>${escapeXml(selectedDocument.name)} Exportación de evidencia</title>
    <style>
      body { font-family: Arial, sans-serif; padding: 32px; color: #111827; }
      h1 { margin-bottom: 8px; font-size: 28px; }
      h2 { margin-top: 28px; font-size: 18px; }
      p { margin: 0 0 12px; color: #4b5563; }
      table { width: 100%; border-collapse: collapse; margin-top: 12px; }
      th, td { border: 1px solid #d1d5db; padding: 10px 12px; text-align: left; }
      th { background: #f3f4f6; }
    </style>
  </head>
  <body>
    <h1>Exportación de evidencia</h1>
    <p>${escapeXml(selectedDocument.name)}</p>
    <p>${highlights.length} resaltados, ${entities.length} elementos extraídos, ${alertsState.length} alertas</p>
    <h2>Elementos extraídos</h2>
    <table>
      <thead><tr><th>Tipo</th><th>Texto</th><th>Página</th><th>Estado</th></tr></thead>
      <tbody>${entityRows}</tbody>
    </table>
    <h2>Alertas</h2>
    <table>
      <thead><tr><th>Título</th><th>Gravedad</th><th>Estado</th></tr></thead>
      <tbody>${alertRows}</tbody>
    </table>
  </body>
</html>`);
    popup.document.close();
    popup.focus();
    popup.print();
  }, [alertsState, entities, highlights.length, selectedDocument]);

  const sourceLinkNotice = selectSourceLinkNotice({
    revisionUnavailable: requestedRevisionUnavailable,
    documentUnavailable: requestedDocumentUnavailable,
    highlightUnavailable: requestedHighlightUnavailable,
    hasSourceClause: Boolean(requestedSourceClause),
    documentFallback: Boolean(requestedDocumentFallback),
  });

  return (
    <div className="space-y-6">
      {pilotEvidence ? (
        <header className="space-y-1" data-testid="evidence-pilot-header">
          <h1 className="text-xl font-bold tracking-tight">Evidencia</h1>
          <p className="text-sm text-muted-foreground">
            Comprueba en el contrato original cada cita en la que se basa un riesgo.
          </p>
          <AiNotice />
        </header>
      ) : (
      <EvidenceHeader
        projectName={projectName}
        documentCount={documents.length}
        entityCount={revisionReadOnly ? 0 : entities.length}
        alertCount={revisionReadOnly ? 0 : alertsState.length}
        readOnlyRevision={revisionReadOnly}
        splitView={splitView}
        onRefresh={handleRefreshClick}
        onExportJson={handleExportJson}
        onExportCsv={handleExportCsv}
        onExportPdf={handleExportPdf}
        onOpenTemplates={() => setIsTemplateOpen(true)}
        onToggleSplitView={() => setSplitView((value) => !value)}
      />
      )}

      {documentsError ? (
        <div className="rounded-md border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive" role="alert">
          {friendlyError(documentsError, "No se pudieron cargar los documentos")}
          <TechnicalDetail error={documentsError} />
        </div>
      ) : null}

      {actionError ? (
        <Alert variant="destructive">
          <AlertDescription>{actionError}</AlertDescription>
        </Alert>
      ) : null}

      {sourceLinkNotice === "revision" && (
        <Alert data-testid="evidence-link-revision-unavailable">
          <AlertDescription>
            Esta versión de la fuente no se puede comprobar con el PDF disponible.
            No se abrió ningún documento ni resaltado para este enlace de versión.
          </AlertDescription>
        </Alert>
      )}
      {sourceLinkNotice === "document" && (
        <Alert data-testid="evidence-link-unavailable">
          <AlertDescription>
            El documento enlazado no está disponible en este proyecto, así que no se abrió ningún otro.
          </AlertDescription>
        </Alert>
      )}
      {sourceLinkNotice === "highlight" && (
        <Alert data-testid="evidence-link-unavailable">
          <AlertDescription>
            No se encontró la evidencia enlazada en este documento. No se seleccionó nada más.
          </AlertDescription>
        </Alert>
      )}
      {sourceLinkNotice === "source-clause" && requestedSourceClause && (
        <Alert data-testid="evidence-link-source-clause">
          <AlertDescription>
            Página {requestedSourceClause.page} de la cláusula {requestedSourceClause.clauseCode ?? requestedSourceClause.id}. La posición exacta no está disponible: localiza el texto en esta página.
          </AlertDescription>
        </Alert>
      )}
      {sourceLinkNotice === "fallback" && (
        <Alert data-testid="evidence-link-document-fallback">
          <AlertDescription>
            No hay resaltado exacto. La evidencia enlazada no indica una página concreta, así que se muestra el documento sin inventar una.
          </AlertDescription>
        </Alert>
      )}

      {requestedQuoteUnavailable ? (
        <p className="mx-4 mt-2 rounded-md border border-warning/40 bg-warning/10 p-3 text-sm" role="status"
          data-testid="evidence-quote-unavailable">
          {QUOTE_UNAVAILABLE_MESSAGE}
        </p>
      ) : null}
      {exactSourceClause && selectedDocument && !requestedRevisionUnavailable && (
        <section
          data-testid="evidence-exact-source"
          data-source-document-id={selectedDocumentId ?? ""}
          data-source-clause-id={exactSourceClause.id}
          aria-label="Cláusula de origen verificada"
          className="rounded-xl border bg-card p-4 text-sm"
        >
          <h2 className="font-semibold">{exactSourceClause.clauseCode ? `Cláusula ${exactSourceClause.clauseCode}` : "Cláusula de origen"}</h2>
          <p className="mt-1 text-muted-foreground" data-testid="evidence-source-document">
            De {selectedDocument.name}
            {exactSourceClause.page !== null ? ` · pág. ${exactSourceClause.page}` : " · página no verificada"}
          </p>
          {exactSourceClause.excerpt ? (
            <blockquote
              data-testid="evidence-source-excerpt"
              className="mt-3 whitespace-pre-wrap border-l-2 pl-3 text-foreground"
            >
              {exactSourceClause.excerpt}
            </blockquote>
          ) : (
            <p data-testid="evidence-source-text-unavailable" className="mt-2 text-muted-foreground">
              El texto original de la cláusula no está disponible; no se ha inventado ninguno.
            </p>
          )}
        </section>
      )}

      {returnReviewItemId ? (
        <Link
          data-testid="evidence-return-to-review"
          href={`/projects/${encodeURIComponent(id)}/review?itemId=${encodeURIComponent(returnReviewItemId)}`}
          className="inline-flex rounded-md border px-3 py-2 text-sm font-medium text-primary hover:underline"
        >
          Volver a la revisión
        </Link>
      ) : null}

      {requestedDocumentId && requestedRevisionId && requestedLocator ? (
        <StructuredSourceRowPanel
          documentId={requestedDocumentId}
          revisionId={requestedRevisionId}
          locator={requestedLocator}
          expectedBlobHash={requestedExpectedHash}
        />
      ) : null}

      {pilotEvidence ? null : <EvidenceRevisionHistoryPanel documentId={selectedDocumentId} projectId={id} />}

      <EvidenceWorkspace
        splitView={splitView}
        readOnlyRevision={revisionReadOnly}
        selectedDocument={requestedRevisionUnavailable ? null : selectedDocument}
        selectedDocumentId={requestedRevisionUnavailable ? null : selectedDocumentId}
        highlights={requestedRevisionUnavailable ? [] : highlights}
        // A finding link opens the exact revision the finding was raised on (download URL carries revision_id).
        selectedRevisionId={requestedRevisionUnavailable ? null : (requestedRevisionId ?? evidenceTarget?.revisionId ?? (pilotEvidence ? pilotFindings.report?.revisionId ?? null : null))}
        activeHighlightId={activeHighlightId}
        activePanelTab={activePanelTab}
        entities={revisionReadOnly ? [] : entities}
        entitiesLoading={entitiesLoading}
        entitiesError={entitiesError}
        alertsState={revisionReadOnly ? [] : alertsState}
        alertsLoading={alertsLoading}
        alertsError={alertsError}
        activeEntityId={activeEntityId}
        highlightSearchQuery={highlightSearchQuery}
        filteredHighlightResults={filteredHighlightResults}
        relationshipViewMode={relationshipViewMode}
        relationshipGraph={relationshipGraph}
        relationshipExplanation={relationshipExplanation}
        evidenceTimeline={evidenceTimeline}
        reviewerIdentityReady={reviewerIdentityReady}
        onHighlightClick={handleHighlightClick}
        onActivePanelTabChange={setActivePanelTab}
        onApproveEntity={handleApproveEntity}
        onRejectEntity={handleRejectEntity}
        onEntityClick={handleEntityClick}
        onSearchQueryChange={setHighlightSearchQuery}
        onSelectPanelItem={syncPanelSelection}
        onRelationshipViewModeChange={setRelationshipViewMode}
        onReviewAlert={requestReviewAlert}
        onResolveAlert={handleResolveAlertClick}
        quote={requestedRevisionUnavailable || (requestedDeadlineId && selectedDocumentId !== requestedDocumentId) ? null : requestedQuote}
        minimal={pilotEvidence ? true : undefined}
        sidePanel={pilotEvidence && selectedDocumentId ? (
          <DocumentQuotesList projectId={id} documentId={selectedDocumentId}
            findings={pilotFindings.report?.findings ?? []} activeFindingId={evidenceTarget?.findingId ?? null} />
        ) : null}
      />

      {pilotEvidence ? null : (
        <EvidenceTemplateDialog
          open={isTemplateOpen}
          templates={EVIDENCE_TEMPLATES}
          selectedTemplate={selectedTemplate}
          onOpenChange={setIsTemplateOpen}
          onSelectTemplate={setSelectedTemplateId}
        />
      )}

      {pilotEvidence && documents.length <= 1 ? null : (
        <EvidenceDocumentsCard
          documents={documents}
          documentsLoading={documentsLoading}
          selectedDocumentId={selectedDocumentId}
          onSelectDocument={setSelectedDocumentId}
        />
      )}

      <EvidenceActionDialog
        pendingAction={pendingAction}
        pendingActionDescription={pendingActionDescription}
        requiresValidationNote={requiresValidationNote}
        validationNote={validationNote}
        onValidationNoteChange={setValidationNote}
        onCancel={() => {
          setPendingAction(null);
          setValidationNote("");
        }}
        onConfirm={handleConfirmPendingActionClick}
      />
    </div>
  );
}
