/** Test Suite ID: JV1-DEADLINE-ALERTS-API */
"use client";

import { useQuery } from "@tanstack/react-query";
import type { RequestedQuote } from "@/lib/pilot-review/evidence-link";
import {
  deadlineQueryKey,
  getProjectDeadlines,
  type ContractDeadlineResponse,
} from "./deadlines-api";

export type DeadlineEvidenceTarget = {
  deadlineId: string;
  documentId: string | null;
  revisionId: string | null;
  clauseId: string | null;
};

export function resolveDeadlineQuote(
  rows: readonly ContractDeadlineResponse[],
  target: DeadlineEvidenceTarget,
): RequestedQuote | null {
  if (!target.documentId || !target.revisionId || !target.clauseId) return null;
  const evidence = rows.find((item) => item.id === target.deadlineId)?.evidence;
  if (
    !evidence ||
    evidence.document_id !== target.documentId ||
    evidence.revision_id !== target.revisionId ||
    evidence.clause_id !== target.clauseId ||
    !Number.isSafeInteger(evidence.page) ||
    evidence.page < 1 ||
    !evidence.quote.trim()
  )
    return null;
  return { page: evidence.page, text: evidence.quote };
}

export function useDeadlineEvidence(
  projectId: string,
  target: DeadlineEvidenceTarget | null,
) {
  const enabled = Boolean(
    target?.documentId && target.revisionId && target.clauseId,
  );
  const query = useQuery({
    queryKey: deadlineQueryKey(projectId),
    queryFn: ({ signal }) => getProjectDeadlines(projectId, signal),
    enabled,
    staleTime: 30_000,
    retry: false,
  });
  if (!target || (enabled && query.isPending))
    return { quote: null, unavailable: false };
  const quote = query.data
    ? resolveDeadlineQuote(query.data.items, target)
    : null;
  return { quote, unavailable: !quote };
}
