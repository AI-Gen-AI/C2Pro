"use client";

/**
 * The findings of the contract analysis of a project, normalised for the pilot surface.
 *
 * Primary source: the project's alerts (B1 contract, ADR-034: `alert_metadata` on each global-review alert), which
 * does not depend on the HITL queue. Fallback, only for legacy runs without B1 alerts: the review queue's latest
 * analysis row and that row's findings. With neither, the report is empty and the screen says so.
 * Control coverage is read from the response when the backend publishes it (`control_coverage`); it is never inferred.
 */
import { useAuth } from "@clerk/nextjs";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { useListProjectAlertsApiV1AlertsProjectsProjectIdGet } from "@/lib/api/generated/alerts/alerts";
import { useListReviewQueueApiV1HitlQueueGet } from "@/lib/api/generated/hitl/hitl";
import { listReviewFindingsApiV1HitlReviewsReviewRowIdFindingsGet } from "@/lib/api/generated/hitl-findings/hitl-findings";
import type { ReviewItemResponse } from "@/lib/api/generated/models";
import { reviewFindingsKey } from "@/components/features/review/useReviewCapabilities";
import { alertToFinding, type B1AlertRow } from "./alert-contract";
import { normalizeFinding, type CoverageInput, type PilotFinding } from "./findings";

export interface PilotReport {
  source: "alerts" | "legacy";
  row: ReviewItemResponse | null;
  rowId: string | null;
  documentId: string | null;
  documentName: string | null;
  createdAt: string | null;
  findings: PilotFinding[];
  coverage: CoverageInput[] | null;
}

function str(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

/** Latest contract-analysis row: has a row id and is not a Budget/Schedule trust candidate. */
export function latestAnalysisRow(items: readonly ReviewItemResponse[]): ReviewItemResponse | null {
  const rows = items.filter((item) => item.row_id && item.trust_kind !== "structured_source");
  rows.sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  return rows[0] ?? null;
}

export function coverageFromItemData(data: Record<string, unknown> | undefined | null): CoverageInput[] | null {
  const diagnostics = data?.diagnostics && typeof data.diagnostics === "object"
    ? (data.diagnostics as Record<string, unknown>)
    : null;
  const raw = data?.control_coverage ?? diagnostics?.control_coverage;
  if (!Array.isArray(raw)) return null;
  const entries = raw.flatMap((entry): CoverageInput[] => {
    if (!entry || typeof entry !== "object") return [];
    const record = entry as Record<string, unknown>;
    const controlId = str(record.epc_control_id) ?? str(record.control_id);
    const status = str(record.status);
    return controlId && status ? [{ controlId, status }] : [];
  });
  return entries.length > 0 ? entries : null;
}

export function usePilotFindings(projectId: string, options: { enabled?: boolean } = {}) {
  const enabled = options.enabled ?? true;
  const { orgId, userId } = useAuth();
  const alertsQuery = useListProjectAlertsApiV1AlertsProjectsProjectIdGet(projectId, undefined, {
    query: { enabled },
  });
  const alertRows = useMemo(
    () => (alertsQuery.data?.items ?? []) as unknown as B1AlertRow[],
    [alertsQuery.data],
  );
  const alertFindings = useMemo(
    () => alertRows.flatMap((alert, index) => {
      const finding = alertToFinding(alert, index);
      return finding ? [finding] : [];
    }),
    [alertRows],
  );
  const alertsSettled = alertsQuery.isSuccess || alertsQuery.isError;
  const useLegacy = enabled && alertsSettled && alertFindings.length === 0;

  const queue = useListReviewQueueApiV1HitlQueueGet(
    { skip: 0, limit: 200, project_id: projectId },
    { query: { enabled: useLegacy, refetchOnMount: "always" } },
  );
  const row = useMemo(() => latestAnalysisRow(queue.data?.items ?? []), [queue.data]);
  const rowId = row?.row_id ?? "";
  const findingsQuery = useQuery({
    queryKey: reviewFindingsKey(orgId, userId, rowId),
    queryFn: ({ signal }) => listReviewFindingsApiV1HitlReviewsReviewRowIdFindingsGet(rowId, signal),
    enabled: useLegacy && rowId !== "",
  });

  const report = useMemo<PilotReport | null>(() => {
    if (alertFindings.length > 0) {
      const metadata = alertRows.map((alert) => alert.alert_metadata ?? {});
      const documentId = metadata.map((m) => str(m.document_id)).find(Boolean) ??
        alertRows.map((a) => a.finding_source?.review_document_id).find(Boolean) ?? null;
      const created = alertRows.map((a) => a.created_at).filter((v): v is string => typeof v === "string").sort();
      return {
        source: "alerts",
        row: null,
        rowId: null,
        documentId: documentId ?? null,
        documentName: metadata.map((m) => str(m.document_filename)).find(Boolean) ?? null,
        createdAt: created.length > 0 ? created[created.length - 1] : null,
        findings: alertFindings,
        coverage: coverageFromItemData(alertsQuery.data as unknown as Record<string, unknown> | undefined),
      };
    }
    if (!row || !findingsQuery.data) return null;
    const data = (row.item_data ?? {}) as Record<string, unknown>;
    return {
      source: "legacy",
      row,
      rowId,
      documentId: str(data.document_id) ?? str(data.documentId) ?? str(data.source_document_id),
      documentName: str(data.document_filename),
      createdAt: row.created_at ?? null,
      findings: findingsQuery.data.findings.map(normalizeFinding),
      coverage: coverageFromItemData(data),
    };
  }, [alertFindings, alertRows, alertsQuery.data, row, rowId, findingsQuery.data]);

  const legacyLoading = useLegacy && (queue.isLoading || (rowId !== "" && findingsQuery.isLoading));
  const isLoading = enabled && (alertsQuery.isLoading || legacyLoading);
  const legacyError = useLegacy ? (queue.error ?? findingsQuery.error) : null;
  // A failure matters only when no source produced a report; an alerts failure alone falls back to the legacy path.
  const error = report || isLoading ? null : ((legacyError ?? (useLegacy && queue.isSuccess ? null : alertsQuery.error)) as Error | null);

  return {
    report,
    isLoading,
    error,
    /** True once every source answered and none has a report: the screen shows an explicit empty state. */
    noAnalysis: enabled && !isLoading && report === null && error === null,
  };
}
