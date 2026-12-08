import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  useEvaluateProjectCoherenceApiV1CoherenceEvaluatePost,
} from "@/lib/api/generated/coherence-engine/coherence-engine";
import { useAnalyzeDocumentApiV1AnalysisAnalyzePost } from "@/lib/api/generated/analysis/analysis";
import { getGetCoherenceDashboardApiCoherenceDashboardProjectIdGetQueryKey } from "@/lib/api/generated/coherence-dashboard/coherence-dashboard";
import { getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey } from "@/lib/api/generated/alerts/alerts";
import { showToast } from "@/lib/ui/toast";

/** `score_reason` the API answers when the project's only evidence is a contract awaiting approval. */
export const CONTRACT_PENDING_APPROVAL = "contract_pending_approval";

export const CONTRACT_PENDING_MESSAGE =
  "Hay un contrato pendiente de aprobación, así que no se ha evaluado nada ni se ha generado índice ni hallazgos. Aprueba el contrato en Revisión para evaluarlo.";

type CoherenceResultSummary = {
  score_reason?: unknown;
  alerts?: unknown[];
  diagnostics?: {
    total_clauses?: unknown;
    clauses_count?: unknown;
  };
};

/** B1 run: findings are decided one by one, so nothing waits for a whole-contract approval. */
export const CONTRACT_ANALYZED_MESSAGE = "Contrato analizado; los hallazgos están en Resumen y Alertas.";

function isContractPending(result: unknown): boolean {
  return (result as CoherenceResultSummary | null)?.score_reason === CONTRACT_PENDING_APPROVAL;
}

function evaluatedToastMessage(result: unknown, selective: boolean): string {
  if (isContractPending(result)) return selective ? CONTRACT_ANALYZED_MESSAGE : CONTRACT_PENDING_MESSAGE;
  const summary = result as CoherenceResultSummary;
  const rawClauseCount =
    summary.diagnostics?.total_clauses ?? summary.diagnostics?.clauses_count;
  const clauseCount =
    typeof rawClauseCount === "number" && Number.isFinite(rawClauseCount)
      ? rawClauseCount
      : 0;
  const findingsCount = Array.isArray(summary.alerts) ? summary.alerts.length : 0;

  return `Evaluadas ${clauseCount} cláusulas, ${findingsCount} hallazgos.`;
}

export function useProjectCoherenceActions(projectId: string, options: { selective?: boolean } = {}) {
  const selective = options.selective ?? false;
  const queryClient = useQueryClient();
  const evaluateMutation = useEvaluateProjectCoherenceApiV1CoherenceEvaluatePost();
  const analyzeMutation = useAnalyzeDocumentApiV1AnalysisAnalyzePost();
  const [contractPendingApproval, setContractPendingApproval] = useState(false);

  const invalidateProjectCoherence = async () => {
    await queryClient.invalidateQueries({
      queryKey: getGetCoherenceDashboardApiCoherenceDashboardProjectIdGetQueryKey(projectId),
    });
    await queryClient.invalidateQueries({
      queryKey: getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey(projectId),
    });
    await queryClient.invalidateQueries({
      queryKey: ["project-documents", projectId],
    });
  };

  const evaluateCoherence = async () => {
    const result = await evaluateMutation.mutateAsync({
      data: { project_id: projectId },
    });
    setContractPendingApproval(isContractPending(result));
    await invalidateProjectCoherence();
    showToast(evaluatedToastMessage(result, selective));
  };

  const rerunAnalysis = async () => {
    await analyzeMutation.mutateAsync({
      data: { project_id: projectId },
    });
    await invalidateProjectCoherence();
    showToast("Análisis completado.");
  };

  return {
    evaluateCoherence,
    rerunAnalysis,
    contractPendingApproval,
    isEvaluating: evaluateMutation.isPending,
    isRerunningAnalysis: analyzeMutation.isPending,
  };
}
