"use client";

/**
 * The findings of the contract analysis of a project, normalised for the pilot surface.
 *
 * Primary source: the project's alerts (B1 contract, ADR-034: `alert_metadata` on each global-review alert), which
 * does not depend on the HITL queue. Fallback, only for legacy runs without B1 alerts: the review queue's latest
 * analysis row and that row's findings. With neither, the report is empty and the screen says so.
 * Control coverage is read from `selective_reviews[].control_coverage` (B1); it is never inferred. When B1 data exists
 * the HITL queue is never consulted, even with zero alerts or a read error.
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
  /** Document revision of the analysis (B1); null for legacy runs. */
  revisionId: string | null;
  /** True when the report comes from a B1 `selective_reviews` entry (per-finding decisions). */
  selective: boolean;
  /** Findings the backend says the analysis produced (B1 `finding_count`); null when not published. */
  findingCount: number | null;
  /**
   * "mismatch" when what the list returned does not add up (finding_count differs from the findings of the
   * revision, a truncated alerts page, or duplicated revision entries). The screen then says so instead of counting.
   */
  integrity: "ok" | "mismatch";
}

/** One `selective_reviews[]` entry of the B1 alert list, as typed locally. */
export interface SelectiveReview {
  documentId: string;
  revisionId: string;
  findingCount: number | null;
  coverage: CoverageInput[];
}

export function selectiveReviewsFromList(data: unknown): SelectiveReview[] | null {
  const raw = data && typeof data === "object" ? (data as Record<string, unknown>).selective_reviews : undefined;
  if (!Array.isArray(raw)) return null;
  return raw.flatMap((entry): SelectiveReview[] => {
    if (!entry || typeof entry !== "object") return [];
    const record = entry as Record<string, unknown>;
    const documentId = str(record.document_id);
    const revisionId = str(record.document_revision_id);
    if (!documentId || !revisionId) return [];
    const count = record.finding_count;
    return [{
      documentId,
      revisionId,
      findingCount: typeof count === "number" && Number.isSafeInteger(count) && count >= 0 ? count : null,
      coverage: coverageFromItemData({ control_coverage: record.control_coverage }) ?? [],
    }];
  });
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
  const allAlertFindings = useMemo(
    () => alertRows.flatMap((alert, index) => {
      const finding = alertToFinding(alert, index);
      return finding ? [finding] : [];
    }),
    [alertRows],
  );
  const reviews = useMemo(() => selectiveReviewsFromList(alertsQuery.data), [alertsQuery.data]);
  const hasB1Data = (reviews?.length ?? 0) > 0 || allAlertFindings.length > 0;

  // Several analyses (documents or revisions): the one whose alerts are newest; without alerts, the last published.
  const selected = useMemo<SelectiveReview | null>(() => {
    if (!reviews || reviews.length === 0) return null;
    const newest = (review: SelectiveReview) => Math.max(
      0,
      ...alertRows
        .filter((alert) => alert.alert_metadata?.document_revision_id === review.revisionId)
        .map((alert) => Date.parse(alert.created_at ?? "") || 0),
    );
    return reviews.reduce((best, review) => (newest(review) >= newest(best) ? review : best));
  }, [reviews, alertRows]);

  const alertFindings = useMemo(
    () => (selected
      ? allAlertFindings.filter((finding) => finding.revisionId === selected.revisionId)
      : allAlertFindings),
    [allAlertFindings, selected],
  );

  // The HITL queue is only for runs with no B1 data at all, and only after the alerts answered successfully.
  const useLegacy = enabled && alertsQuery.isSuccess && !hasB1Data;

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
    if (hasB1Data) {
      const metadata = alertRows
        .filter((alert) => !selected || alert.alert_metadata?.document_revision_id === selected.revisionId)
        .map((alert) => alert.alert_metadata ?? {});
      const created = alertRows
        .filter((alert) => !selected || alert.alert_metadata?.document_revision_id === selected.revisionId)
        .map((alert) => alert.created_at)
        .filter((v): v is string => typeof v === "string")
        .sort();
      const documentId = selected?.documentId ??
        metadata.map((m) => str(m.document_id)).find(Boolean) ?? null;
      const totalOfList = typeof (alertsQuery.data as { total?: unknown } | undefined)?.total === "number"
        ? (alertsQuery.data as { total: number }).total
        : null;
      const truncated = totalOfList !== null && alertRows.length < totalOfList;
      const duplicated = reviews !== null &&
        new Set(reviews.map((r) => `${r.documentId}/${r.revisionId}`)).size !== reviews.length;
      const countMismatch = selected !== null && selected.findingCount !== alertFindings.length;
      return {
        source: "alerts",
        row: null,
        rowId: null,
        documentId,
        documentName: metadata.map((m) => str(m.document_filename)).find(Boolean) ?? null,
        createdAt: created.length > 0 ? created[created.length - 1] : null,
        findings: alertFindings,
        coverage: selected ? selected.coverage : null,
        revisionId: selected?.revisionId ?? null,
        selective: selected !== null,
        findingCount: selected?.findingCount ?? null,
        integrity: truncated || duplicated || countMismatch ? "mismatch" : "ok",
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
      revisionId: null,
      selective: false,
      findingCount: null,
      integrity: "ok",
    };
  }, [hasB1Data, alertFindings, alertRows, alertsQuery.data, selected, reviews, row, rowId, findingsQuery.data]);

  const legacyLoading = useLegacy && (queue.isLoading || (rowId !== "" && findingsQuery.isLoading));
  const isLoading = enabled && (alertsQuery.isLoading || legacyLoading);
  const legacyError = useLegacy ? (queue.error ?? findingsQuery.error) : null;
  // An alerts read error is an error: it never silently falls back to the HITL queue (a B1 run may exist behind it).
  const error = report || isLoading ? null : ((legacyError ?? alertsQuery.error) as Error | null);

  return {
    report,
    isLoading,
    error,
    /** True once every source answered and none has a report: the screen shows an explicit empty state. */
    noAnalysis: enabled && !isLoading && report === null && error === null,
  };
}
