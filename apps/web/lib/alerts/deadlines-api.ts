/** Test Suite ID: JV1-DEADLINE-ALERTS-API */
import { orvalApiClient } from "@/lib/api/client";

// Mirror of the Orval models and operations in C2Pro #1437 (still unmerged).
// Replace with generated imports when that OpenAPI change lands.
export type AlertSeverity = "low" | "medium" | "high" | "critical";
export type DeadlineStatus =
  "unconfirmed" | "on_track" | "at_risk" | "completed";
export type ContractDeadlineResponseProposal =
  "unvalidated" | "validated_by_c2pro" | "at_risk_by_schedule";
export interface DeadlineEvidence {
  revision_id: string;
  document_id: string;
  clause_id: string;
  quote: string;
  page: number;
  page_end: number;
}
export interface DeadlineScheduleMatch {
  activity_id: string;
  activity_name: string;
  planned_date: string;
  confidence: number;
}
export interface ContractDeadlineResponse {
  id: string;
  alert_id: string;
  title: string;
  source?: "contract_clause";
  due_date: string | null;
  unresolved_reason: string | null;
  as_of: string;
  days_remaining: number | null;
  severity: AlertSeverity | null;
  status: DeadlineStatus;
  proposal?: ContractDeadlineResponseProposal;
  schedule_match?: DeadlineScheduleMatch | null;
  evidence: DeadlineEvidence;
}
export interface ContractDeadlineListResponse {
  items: ContractDeadlineResponse[];
}
export interface DeadlineStatusPatch {
  status: DeadlineStatus;
  comment?: string | null;
}

function deadlinesUrl(projectId: string) {
  return `/api/v1/projects/${encodeURIComponent(projectId)}/deadlines`;
}

export const deadlineQueryKey = (projectId: string) =>
  [deadlinesUrl(projectId)] as const;

export async function getProjectDeadlines(
  projectId: string,
  signal?: AbortSignal,
) {
  const response = await orvalApiClient<ContractDeadlineListResponse>({
    url: deadlinesUrl(projectId),
    method: "GET",
    signal,
  });
  if (!Array.isArray(response?.items))
    throw new Error("Invalid deadline list response");
  return response;
}

export async function patchDeadlineStatus(
  projectId: string,
  deadlineId: string,
  data: DeadlineStatusPatch,
) {
  const response = await orvalApiClient<ContractDeadlineResponse>({
    url: `${deadlinesUrl(projectId)}/${encodeURIComponent(deadlineId)}/status`,
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    data,
  });
  if (response?.id !== deadlineId)
    throw new Error("Invalid deadline update response");
  return response;
}
