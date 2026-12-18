import { useQueries, useQuery } from "@tanstack/react-query";
import { apiClient } from "@/lib/api/client";
import type { DocumentListResponse } from "@/lib/api/generated/models/documentListResponse";
import type { RevisionStatus } from "@/lib/api/generated/models/revisionStatus";
import type { TimelineItemResponse } from "@/lib/api/generated/models/timelineItemResponse";

export type ChangeItem = Omit<TimelineItemResponse, "provenance"> & {
  provenance?: { source_revision_id?: string; target_revision_id?: string };
};

export const DOCUMENT_TYPE_LABEL: Readonly<Record<string, string>> = {
  contract: "Contrato",
  budget: "Presupuesto",
  schedule: "Cronograma",
  drawing: "Plano",
  specification: "Especificación",
  technical_spec: "Especificación técnica",
  wbs: "Desglose del trabajo",
  other: "Otro documento",
};

const COMPARISON_EVENTS = new Set(["revision.changed", "revision.recomputed", "revision.reinterpreted"]);

export function isComparison(item: ChangeItem) {
  return COMPARISON_EVENTS.has(item.event_type);
}

export function revisionPairLabel(item: ChangeItem, revisions?: RevisionStatus[]) {
  const { target_revision_id: targetId, source_revision_id: sourceId } = item.provenance ?? {};
  // The API assigns rev_no in creation order. Neither the event's position in
  // the timeline nor the last uploaded revision identifies its actual baseline.
  const numberFor = (id?: string) => id ? revisions?.find((revision) => revision.revision_id === id)?.rev_no : undefined;
  const target = numberFor(targetId);
  const source = numberFor(sourceId);
  if (target == null) return "Versión no disponible";
  if (!isComparison(item)) return `v${target}`;
  return source != null && sourceId !== targetId ? `v${target} frente a v${source}` : `v${target} frente a la versión anterior`;
}

export function useTimelineDocuments(projectId: string, items: ChangeItem[]) {
  const ids = [...new Set(items.flatMap((item) => item.document_id ? [item.document_id] : []))];
  const documents = useQuery({
    queryKey: ["timeline-documents", projectId],
    enabled: ids.length > 0,
    queryFn: async ({ signal }) => (await apiClient.get<DocumentListResponse>(`/projects/${projectId}/documents`, {
      params: { limit: 100 },
      signal,
    })).data.items,
    staleTime: Infinity,
    retry: false,
  });
  const revisions = useQueries({
    queries: ids.map((id) => ({
      queryKey: ["timeline-revisions", projectId, id],
      queryFn: async ({ signal }: { signal: AbortSignal }) => (await apiClient.get<RevisionStatus[]>(`/documents/${id}/revisions`, { signal })).data,
      staleTime: Infinity,
      retry: false,
    })),
  });
  return {
    documents: new Map(documents.data?.map((doc) => [doc.id, doc])),
    documentsLoading: documents.isLoading,
    revisions: new Map(ids.map((id, index) => [id, revisions[index].data])),
  };
}

export const SUMMARY_LABEL = { added: "Añadidos", modified: "Modificados", removed: "Eliminados" } as const;
export const SUMMARY_TYPES = ["added", "modified", "removed"] as const;

type ComparisonDetail = { changes: { change_type?: string }[] };

export function useTimelineSummary(projectId: string, items: ChangeItem[]) {
  // Historical results remain visible in the log but do not add the same
  // comparison's changes to the summary a second time.
  const comparisons = items.filter((item) => isComparison(item) && item.effective !== false);
  const withDetail = comparisons.filter((item) => item.document_id && item.provenance?.target_revision_id);
  const details = useQueries({
    queries: withDetail.map((item) => ({
      queryKey: ["timeline-comparison", projectId, item.document_id, item.provenance?.target_revision_id, item.event_id],
      queryFn: async ({ signal }: { signal: AbortSignal }) => (await apiClient.get<ComparisonDetail>(
        `/projects/${projectId}/documents/${item.document_id}/changes/${item.provenance?.target_revision_id}`,
        { signal, params: { event_id: item.event_id } },
      )).data,
      staleTime: Infinity,
      retry: false,
    })),
  });
  const counts = { added: 0, modified: 0, removed: 0 };
  for (const detail of details) {
    for (const { change_type } of detail.data?.changes ?? []) {
      if (change_type === "added" || change_type === "modified" || change_type === "removed") counts[change_type]++;
    }
  }
  return {
    counts,
    loading: details.some((detail) => detail.isPending),
    incomplete: comparisons.length !== withDetail.length || details.some((detail) => detail.isError),
    hasResults: details.some((detail) => detail.isSuccess),
  };
}
