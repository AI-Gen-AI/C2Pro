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
import type { DecisionCounts } from "./risk-register";

export interface PilotReport {
  source: "alerts" | "legacy";
  row: ReviewItemResponse | null;
  rowId: string | null;
  documentId: string | null;
  documentName: string | null;
  createdAt: string | null;
  findings: PilotFinding[];
  coverage: CoverageInput[] | null;
  coverageStatus?: GlobalCoverageStatus;
  sectionCoverage?: SectionCoverage[];
  unexaminedControls?: string[];
  /** Document revision of the analysis (B1); null for legacy runs. */
  revisionId: string | null;
  /** True when the report comes from a B1 `selective_reviews` entry (per-finding decisions). */
  selective: boolean;
  /** Server decision counts of the selected analysis (B1 Enmienda 1); null when not published. */
  decisionCounts?: DecisionCounts | null;
  /** Findings the backend says the analysis produced (B1 `finding_count`); null when not published. */
  findingCount: number | null;
  /**
   * "mismatch" when what the list returned does not add up (finding_count differs from the findings of the
   * revision, a truncated alerts page, or duplicated revision entries). The screen then says so instead of counting.
   */
  integrity: "ok" | "mismatch";
}

export interface PilotDocumentOption {
  documentId: string;
  revisionId: string;
  name: string | null;
}

/** One `selective_reviews[]` entry of the B1 alert list, as typed locally. */
export interface SelectiveReview {
  documentId: string;
  revisionId: string;
  findingCount: number | null;
  coverage: CoverageInput[];
  /** Server-published decision counts (ADR-034 Enmienda 1); null when the list does not carry them. */
  counts: DecisionCounts | null;
  coverageStatus: GlobalCoverageStatus;
  sectionCoverage?: SectionCoverage[];
  unexaminedControls?: string[];
}

export type GlobalCoverageStatus = "COMPLETE" | "COMPLETE_WITH_GAPS" | "UNKNOWN" | "LEGACY";

export interface SectionCoverage {
  pageStart: number;
  pageEnd: number;
  status: "EXAMINED" | "NOT_EXAMINED";
}

function sectionCoverageFromList(raw: unknown, pageCount: unknown): SectionCoverage[] | undefined {
  if (!Array.isArray(raw) || typeof pageCount !== "number" || !Number.isSafeInteger(pageCount) || pageCount < 1) return undefined;
  const rows: SectionCoverage[] = [];
  let previousEnd = 0;
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") return undefined;
    const { page_start: start, page_end: end, status } = entry;
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) ||
        start !== previousEnd + 1 || end < start || end > pageCount ||
        (status !== "EXAMINED" && status !== "NOT_EXAMINED")) return undefined;
    rows.push({ pageStart: start, pageEnd: end, status });
    previousEnd = end;
  }
  return previousEnd === pageCount ? rows : undefined;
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
    const sections = sectionCoverageFromList(record.section_coverage, record.page_count);
    const rawControls = record.unexamined_controls;
    const controls = Array.isArray(rawControls)
      ? rawControls.filter((id): id is string => typeof id === "string" && /^EPC-(0[1-9]|1[0-9]|20)$/.test(id))
      : undefined;
    const invalidControls = rawControls != null && (!Array.isArray(rawControls) || controls?.length !== rawControls.length);
    // The server outcome is authoritative; malformed details cannot upgrade it.
    // Only the explicit legacy marker may bypass the inventory requirement.
    let coverageStatus: GlobalCoverageStatus = "UNKNOWN";
    if (record.coverage_status === "COMPLETE_WITH_GAPS") {
      coverageStatus = "COMPLETE_WITH_GAPS";
    } else if (record.coverage_status === "COMPLETE" && sections &&
        sections.every((row) => row.status === "EXAMINED") && !invalidControls && !controls?.length) {
      coverageStatus = "COMPLETE";
    } else if (record.coverage_status === "LEGACY" && record.section_coverage == null &&
        record.page_count == null && rawControls == null) {
      coverageStatus = "LEGACY";
    }
    return [{
      documentId,
      revisionId,
      findingCount: typeof count === "number" && Number.isSafeInteger(count) && count >= 0 ? count : null,
      coverage: coverageFromItemData({ control_coverage: record.control_coverage }) ?? [],
      counts: decisionCountsFromWire(record.counts),
      coverageStatus,
      sectionCoverage: sections,
      unexaminedControls: controls,
    }];
  });
}

/**
 * The analysis of the latest selective run: the entry whose revision owns the most recently created alert. Entries
 * without alerts (a run with zero findings) rank behind those with alerts; on a tie the later entry of the list wins.
 */
export function latestSelectiveReview(
  reviews: readonly SelectiveReview[],
  alerts: readonly B1AlertRow[],
): SelectiveReview | null {
  if (reviews.length === 0) return null;
  if (reviews.length === 1) return reviews[0];
  const latestByRevision = new Map<string, number>();
  for (const alert of alerts) {
    const revision = str(alert.alert_metadata?.document_revision_id);
    const at = typeof alert.created_at === "string" ? Date.parse(alert.created_at) : Number.NaN;
    if (!revision || Number.isNaN(at)) continue;
    latestByRevision.set(revision, Math.max(latestByRevision.get(revision) ?? Number.NEGATIVE_INFINITY, at));
  }
  let best = reviews[reviews.length - 1];
  let bestAt = latestByRevision.get(best.revisionId) ?? Number.NEGATIVE_INFINITY;
  for (let index = reviews.length - 2; index >= 0; index -= 1) {
    const at = latestByRevision.get(reviews[index].revisionId) ?? Number.NEGATIVE_INFINITY;
    if (at > bestAt) {
      best = reviews[index];
      bestAt = at;
    }
  }
  return best;
}

function decisionCountsFromWire(raw: unknown): DecisionCounts | null {
  if (!raw || typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  const read = (key: string) =>
    typeof record[key] === "number" && Number.isSafeInteger(record[key]) && (record[key] as number) >= 0
      ? (record[key] as number)
      : null;
  const [confirmedHuman, acceptedAuto, dismissed, pendingDecision] =
    ["confirmed_human", "accepted_auto", "dismissed", "pending_decision"].map(read);
  return confirmedHuman === null || acceptedAuto === null || dismissed === null || pendingDecision === null
    ? null
    : { confirmedHuman, acceptedAuto, dismissed, pendingDecision };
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
    // Keep malformed states when the control ID is known: dropping a row
    // would hide duplicates and could turn an ambiguous control into CUBIERTO.
    const status = str(record.status) ?? "NO_EVALUADO";
    return controlId ? [{ controlId, status }] : [];
  });
  return entries.length > 0 ? entries : null;
}

export function usePilotFindings(
  projectId: string,
  options: { enabled?: boolean; documentId?: string | null } = {},
) {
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

  // One entry per (document, revision), each current for its own document (B1 contract). The analysis shown is the one
  // of the document being viewed: a single entry is that one; with several documents the caller must choose
  // (`options.documentId`) and the screen shows a selector. It is never "the newest alert".
  const documents = useMemo<PilotDocumentOption[]>(
    () => (reviews ?? []).map((review) => ({
      documentId: review.documentId,
      revisionId: review.revisionId,
      name: alertRows
        .map((alert) => alert.alert_metadata)
        .find((m) => m?.document_revision_id === review.revisionId && str(m?.document_filename))
        ?.document_filename as string | undefined ?? null,
    })),
    [reviews, alertRows],
  );
  const requestedDocumentId = options.documentId ?? null;
  // Nothing to choose any more: with several analyses the report opens on the latest selective run (the one whose
  // findings were created last) and the selector only switches to another document.
  const needsDocumentChoice = false;
  const selected = useMemo<SelectiveReview | null>(() => {
    if (!reviews || reviews.length === 0) return null;
    if (requestedDocumentId !== null) {
      return reviews.filter((review) => review.documentId === requestedDocumentId).at(-1) ?? null;
    }
    return latestSelectiveReview(reviews, alertRows);
  }, [reviews, requestedDocumentId, alertRows]);
  // A document the list does not know (stale link): the B1 data exists but nothing can be shown for it.
  const documentUnknown = (reviews?.length ?? 0) > 0 && requestedDocumentId !== null && selected === null;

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
    if (needsDocumentChoice || documentUnknown) return null;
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
        reviews.filter((r) => r.documentId === selected?.documentId).length > 1;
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
        // "LEGACY" is a server outcome of a pre-inventory run. B1 alerts with no matching `selective_reviews` entry
        // are an incomplete read, never a historical result: the card then says coverage is not accredited.
        coverageStatus: selected?.coverageStatus ?? "UNKNOWN",
        sectionCoverage: selected?.sectionCoverage,
        unexaminedControls: selected?.unexaminedControls,
        revisionId: selected?.revisionId ?? null,
        selective: selected !== null,
        decisionCounts: selected?.counts ?? null,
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
      coverageStatus: "LEGACY",
      revisionId: null,
      selective: false,
      decisionCounts: null,
      findingCount: null,
      integrity: "ok",
    };
  }, [needsDocumentChoice, documentUnknown, hasB1Data, alertFindings, alertRows, alertsQuery.data, selected, reviews, row, rowId, findingsQuery.data]);

  const legacyLoading = useLegacy && (queue.isLoading || (rowId !== "" && findingsQuery.isLoading));
  const isLoading = enabled && (alertsQuery.isLoading || legacyLoading);
  const legacyError = useLegacy ? (queue.error ?? findingsQuery.error) : null;
  // An alerts read error is an error: it never silently falls back to the HITL queue (a B1 run may exist behind it).
  const error = report || isLoading ? null : ((legacyError ?? alertsQuery.error) as Error | null);

  return {
    report,
    isLoading,
    error,
    /** Analyses available (B1 `selective_reviews`), for the document selector. */
    documents,
    /** Document of the report on screen (the requested one, or the latest selective run). */
    selectedDocumentId: report?.documentId ?? selected?.documentId ?? null,
    /** Always false: with several analyses the latest selective run is shown until another is picked. */
    needsDocumentChoice,
    /** The requested document has no analysis in the list. */
    documentUnknown,
    /** True once every source answered and none has a report: the screen shows an explicit empty state. */
    noAnalysis: enabled && !isLoading && report === null && error === null && !needsDocumentChoice && !documentUnknown,
  };
}
