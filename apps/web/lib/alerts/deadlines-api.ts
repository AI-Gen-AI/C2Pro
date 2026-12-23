/** Test Suite ID: JV1-DEADLINE-ALERTS-API */
import { orvalApiClient } from "@/lib/api/client";

// Mirror the API contract from #1437. Switch to generated imports once
// its OpenAPI types are available on integration.
export type AlertSeverity = "low" | "medium" | "high" | "critical";
export type DeadlineStatus =
  "unconfirmed" | "on_track" | "at_risk" | "completed";
export type ContractDeadlineResponseProposal =
  "unvalidated" | "validated_by_c2pro" | "at_risk_by_schedule";
export type DeadlineForecastStatus = "on_track" | "at_risk";
const DEADLINE_DISPLAY_STATUSES = [
  "vencido_sin_confirmar",
  "completed",
  "on_track",
  "at_risk",
  "validated_by_c2pro",
  "at_risk_by_schedule",
  "unvalidated",
] as const;
export type DeadlineDisplayStatus = (typeof DEADLINE_DISPLAY_STATUSES)[number];

export interface DeadlineEvidence {
  revision_id: string;
  document_id: string;
  clause_id: string;
  clause?: string | null;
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
  display_status: DeadlineDisplayStatus;
  forecast_status: DeadlineForecastStatus | null;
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

function hasDeadlinePresentation(row: ContractDeadlineResponse) {
  return (
    row != null &&
    DEADLINE_DISPLAY_STATUSES.includes(row.display_status) &&
    (row.forecast_status === null ||
      row.forecast_status === "on_track" ||
      row.forecast_status === "at_risk")
  );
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
  if (
    !Array.isArray(response?.items) ||
    !response.items.every(hasDeadlinePresentation)
  )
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
  if (response?.id !== deadlineId || !hasDeadlinePresentation(response))
    throw new Error("Invalid deadline update response");
  return response;
}
