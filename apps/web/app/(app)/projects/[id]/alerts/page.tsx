/**
 * Test Suite ID: TASK-1347
 * Route Coverage: Project alerts page uses generated backend alerts client
 */
"use client";

import { useParams } from "next/navigation";
import { useCallback, useMemo, useState } from "react";
import { AlertReviewCenter, type ReviewAlert } from "@/components/features/alerts/AlertReviewCenter";
import { DeadlineAlertsPreview } from "@/components/features/alerts/DeadlineAlertsPreview";
import { TechnicalDetail } from "@/components/ui/technical-detail";
import { friendlyError } from "@/lib/ui/user-messages";
import { structuredSourcesOf } from "@/lib/alerts/structured-sources";
import { isInternalIdentifier, severityLevel } from "@/lib/alerts/alert-presentation";
import { provisionalAlertFields, type ProvisionalAlertSource } from "@/lib/pilot-review/alert-contract";
import {
  getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey,
  reviewAlertApiV1AlertsAlertIdReviewPost,
  resolveAlertApiV1AlertsAlertIdResolvePost,
  useListProjectAlertsApiV1AlertsProjectsProjectIdGet,
} from "@/lib/api/generated/alerts/alerts";
import { getGetCoherenceDashboardApiCoherenceDashboardProjectIdGetQueryKey } from "@/lib/api/generated/coherence-dashboard/coherence-dashboard";
import { useQueryClient } from "@tanstack/react-query";
import { COHERENCE_UNAVAILABLE_NOTE, isSystemGatingAlert } from "@/lib/alerts/alert-presentation";
import { AlertsRegister } from "@/components/features/pilot/AlertsRegister";
import { DocumentSelector } from "@/components/features/pilot/DocumentSelector";
import { usePilotFindings } from "@/lib/pilot-review/use-pilot-findings";

const SEVERITY_MAP: Record<string, ReviewAlert["severity"]> = {
  critical: "critical",
  high: "high",
  medium: "medium",
  low: "low",
};

const STATUS_MAP: Record<string, ReviewAlert["status"]> = {
  open: "pending",
  acknowledged: "approved",
  resolved: "approved",
  dismissed: "rejected",
  rejected: "rejected",
};

function mapAlertToReviewAlert(alert: ProvisionalAlertSource & {
  id: string;
  category: string;
  severity: string;
  severity_status?: "ASSESSED" | "PROPOSED_UNVALIDATED" | "UNASSESSED";
  severity_proposed?: "critical" | "high" | "medium" | "low" | null;
  finding_source?: {
    review_document_id?: string | null;
    clause_ref?: string | null;
    quote?: string | null;
    page_number?: number | null;
  } | null;
  rule_code?: string;
  status: string;
  message: string;
  source_clause_id?: string | null;
  evidence_status?: "VERIFIED" | "NOT_VERIFIED" | null;
  detection_evidence?: {
    source_clause_id?: string | null;
    source_document_id?: string | null;
    source_locator?: string | null;
    claim?: string | null;
    quote?: string | null;
    structured_sources?: Array<{
      family: string;
      document_id: string;
      revision_id: string;
      source_locator: string;
      blob_sha256?: string | null;
    }> | null;
  } | null;
}): ReviewAlert {
  const persistedClauseId = alert.source_clause_id ?? undefined;
  const clauseId =
    persistedClauseId ?? alert.detection_evidence?.source_clause_id ?? undefined;
  const sourceDocumentId =
    alert.detection_evidence?.source_document_id ?? undefined;
  const finding = alert.finding_source ?? null;
  const clauseLabel = [finding?.clause_ref, alert.detection_evidence?.source_locator].find(
    (value): value is string =>
      typeof value === "string" && value.trim().length > 0 && !isInternalIdentifier(value),
  );
  // An unknown severity value is not an assessment: never shown as one.
  const severityStatus =
    alert.severity_status ?? (severityLevel(alert.severity) ? "ASSESSED" : "UNASSESSED");
  const severityProposed = severityLevel(alert.severity_proposed);

  return {
    id: alert.id,
    title: alert.message,
    severity: SEVERITY_MAP[alert.severity] ?? "medium",
    status: STATUS_MAP[alert.status] ?? "pending",
    backendStatus: alert.status,
    severityStatus,
    ...(severityProposed ? { severityProposed } : {}),
    ...(alert.rule_code ? { ruleCode: alert.rule_code } : {}),
    ...(clauseLabel ? { clauseLabel } : {}),
    ...(finding
      ? {
          findingReview: {
            ...(finding.review_document_id ? { documentId: finding.review_document_id } : {}),
            ...(finding.quote ? { quote: finding.quote } : {}),
            ...(typeof finding.page_number === "number" && finding.page_number >= 1
              ? { pageNumber: finding.page_number }
              : {}),
          },
        }
      : {}),
    ...(alert.evidence_status ? { evidenceStatus: alert.evidence_status } : {}),
    ...(clauseId ? { clauseId } : {}),
    ...(persistedClauseId && sourceDocumentId
      ? { addressableClauseId: persistedClauseId, sourceDocumentId }
      : {}),
    ...(alert.detection_evidence?.claim
      ? { evidenceClaim: alert.detection_evidence.claim }
      : {}),
    ...(alert.detection_evidence?.quote
      ? { evidenceQuote: alert.detection_evidence.quote }
      : {}),
    ...provisionalAlertFields(alert),
    ...(structuredSourcesOf(alert.detection_evidence?.structured_sources).length
      ? { structuredSources: structuredSourcesOf(alert.detection_evidence?.structured_sources) }
      : {}),
  };
}

export default function AlertsPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const queryClient = useQueryClient();
  const [documentId, setDocumentId] = useState<string | null>(null);
  const pilot = usePilotFindings(id, { documentId });
  const { data, isLoading, error } =
    useListProjectAlertsApiV1AlertsProjectsProjectIdGet(id, undefined);

  const gatingAlert = (data?.items ?? []).some((item) => isSystemGatingAlert(item));
  const alerts = useMemo(() =>
    (data?.items ?? []).filter((item) => !isSystemGatingAlert(item)).map(mapAlertToReviewAlert),
    [data?.items]
  );

  const refreshProjectState = useCallback(async () => {
    await Promise.all([
      queryClient.invalidateQueries({
        queryKey: getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey(id),
      }),
      queryClient.invalidateQueries({
        queryKey: getGetCoherenceDashboardApiCoherenceDashboardProjectIdGetQueryKey(id),
      }),
    ]);
  }, [id, queryClient]);

  const approveAlert = useCallback(
    async (alertId: string) => {
      await reviewAlertApiV1AlertsAlertIdReviewPost(alertId, {
        decision: "approve",
        comment: "",
      });
      await refreshProjectState();
    },
    [refreshProjectState],
  );

  const rejectAlert = useCallback(
    async (alertId: string, reason: string) => {
      await reviewAlertApiV1AlertsAlertIdReviewPost(alertId, {
        decision: "reject",
        comment: reason,
      });
      await refreshProjectState();
    },
    [refreshProjectState],
  );

  const resolveAlert = useCallback(
    async (alertId: string, resolution: string, rootCause?: string) => {
      await resolveAlertApiV1AlertsAlertIdResolvePost(alertId, {
        resolution,
        root_cause: rootCause ?? null,
      });
      await refreshProjectState();
    },
    [refreshProjectState],
  );

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-24 text-muted-foreground">
        Cargando las alertas…
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-24 text-destructive" role="alert">
        {friendlyError(error, "No se pudieron cargar las alertas")}
        <TechnicalDetail error={error} />
      </div>
    );
  }

  // Development opt-in only until G1 publishes the deadline-alert contract.
  const deadlinePreview = process.env.NODE_ENV === "development" &&
    process.env.NEXT_PUBLIC_PREVIEW_DEADLINE_ALERTS === "1" ? <DeadlineAlertsPreview key={id} /> : null;

  if (pilot.report?.selective || pilot.needsDocumentChoice) {
    return (
      <div className="space-y-4">
        <DocumentSelector documents={pilot.documents ?? []} value={documentId ?? pilot.selectedDocumentId ?? null} onChange={setDocumentId}
          required={pilot.needsDocumentChoice ?? false} />
        {pilot.report ? <AlertsRegister key={pilot.report.documentId ?? "doc"} projectId={id} report={pilot.report} /> : null}
        {deadlinePreview}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {gatingAlert ? (
        <p role="note" className="rounded-md border bg-muted/40 px-3 py-2 text-sm text-muted-foreground" data-testid="coherence-unavailable-note">
          {COHERENCE_UNAVAILABLE_NOTE}
        </p>
      ) : null}
      <AlertReviewCenter
        projectId={id}
        alerts={alerts}
        onApprove={approveAlert}
        onReject={rejectAlert}
        onResolve={resolveAlert}
      />
      {deadlinePreview}
    </div>
  );
}

