"use client";

/**
 * The findings of the most recent contract analysis of a project, normalised for the pilot surface.
 *
 * Source: the project's review queue (latest analysis row) and that row's findings read model. Both are existing
 * endpoints. Control coverage is read from the row's `item_data.control_coverage` when the backend publishes it;
 * otherwise the screens derive it from the findings.
 */
import { useAuth } from "@clerk/nextjs";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import {
  useListReviewQueueApiV1HitlQueueGet,
} from "@/lib/api/generated/hitl/hitl";
import { listReviewFindingsApiV1HitlReviewsReviewRowIdFindingsGet } from "@/lib/api/generated/hitl-findings/hitl-findings";
import type { ReviewItemResponse } from "@/lib/api/generated/models";
import { reviewFindingsKey } from "@/components/features/review/useReviewCapabilities";
import { normalizeFinding, type CoverageInput, type PilotFinding } from "./findings";

export interface PilotReport {
  row: ReviewItemResponse;
  rowId: string;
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
  const raw = data?.control_coverage;
  if (!Array.isArray(raw)) return null;
  const entries = raw.flatMap((entry): CoverageInput[] => {
    if (!entry || typeof entry !== "object") return [];
    const record = entry as Record<string, unknown>;
    const controlId = str(record.epc_control_id) ?? str(record.control_id);
    const status = str(record.status);
    return controlId && status ? [{ controlId, status: status as CoverageInput["status"] }] : [];
  });
  return entries.length > 0 ? entries : null;
}

export function usePilotFindings(projectId: string) {
  const { orgId, userId } = useAuth();
  const queue = useListReviewQueueApiV1HitlQueueGet(
    { skip: 0, limit: 200, project_id: projectId },
    { query: { refetchOnMount: "always" } },
  );
  const row = useMemo(() => latestAnalysisRow(queue.data?.items ?? []), [queue.data]);
  const rowId = row?.row_id ?? "";
  const findingsQuery = useQuery({
    queryKey: reviewFindingsKey(orgId, userId, rowId),
    queryFn: ({ signal }) => listReviewFindingsApiV1HitlReviewsReviewRowIdFindingsGet(rowId, signal),
    enabled: rowId !== "",
  });

  const report = useMemo<PilotReport | null>(() => {
    if (!row || !findingsQuery.data) return null;
    const data = (row.item_data ?? {}) as Record<string, unknown>;
    return {
      row,
      rowId,
      documentId: str(data.document_id) ?? str(data.documentId) ?? str(data.source_document_id),
      documentName: str(data.document_filename),
      createdAt: row.created_at ?? null,
      findings: findingsQuery.data.findings.map(normalizeFinding),
      coverage: coverageFromItemData(data),
    };
  }, [row, rowId, findingsQuery.data]);

  return {
    report,
    isLoading: queue.isLoading || (rowId !== "" && findingsQuery.isLoading),
    error: (queue.error ?? findingsQuery.error) as Error | null,
    /** True once the queue answered and there is no analysis row yet. */
    noAnalysis: queue.isSuccess && row === null,
  };
}
