"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import {
  getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey,
  reviewAlertApiV1AlertsAlertIdReviewPost,
} from "@/lib/api/generated/alerts/alerts";
import { getGetCoherenceDashboardApiCoherenceDashboardProjectIdGetQueryKey } from "@/lib/api/generated/coherence-dashboard/coherence-dashboard";
import type { PilotFinding } from "./findings";

export type FindingDecision = "CONFIRMED" | "DISMISSED";

export const REASON_REQUIRED_MESSAGE = "Escribe el motivo para registrar «No procede».";

/**
 * The B1 decision of a finding: the ONLY path is `POST /alerts/{alert_id}/review` (ADR-034). "Confirmar" is an approve
 * without comment; "No procede" is a reject and needs a reason. Afterwards the project's alerts are read again, so every
 * screen shows the stored state and not a local guess.
 */
export function useFindingDecision(projectId: string) {
  const queryClient = useQueryClient();
  return useCallback(async (finding: PilotFinding, action: FindingDecision, reason: string) => {
    const comment = action === "CONFIRMED" ? "" : reason.trim();
    if (action === "DISMISSED" && !comment) throw new Error(REASON_REQUIRED_MESSAGE);
    await reviewAlertApiV1AlertsAlertIdReviewPost(finding.id, {
      decision: action === "CONFIRMED" ? "approve" : "reject",
      comment,
    });
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey(projectId) }),
      queryClient.invalidateQueries({
        queryKey: getGetCoherenceDashboardApiCoherenceDashboardProjectIdGetQueryKey(projectId),
      }),
    ]);
  }, [projectId, queryClient]);
}
