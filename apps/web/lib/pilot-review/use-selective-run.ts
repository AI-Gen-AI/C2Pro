"use client";

import { useListProjectAlertsApiV1AlertsProjectsProjectIdGet } from "@/lib/api/generated/alerts/alerts";
import { selectiveReviewsFromList } from "./use-pilot-findings";

/**
 * True when the project has a B1 (ADR-034) selective-review run: the contract was analysed and each finding is
 * decided on its own, so a contract "pending approval" is not a gate on anything. Same alerts query as the rest of
 * the pilot surface, so it adds no request.
 */
export function useSelectiveRun(projectId: string): { selective: boolean; isLoading: boolean } {
  const query = useListProjectAlertsApiV1AlertsProjectsProjectIdGet(projectId, undefined);
  return {
    selective: (selectiveReviewsFromList(query.data)?.length ?? 0) > 0,
    isLoading: query.isLoading,
  };
}
