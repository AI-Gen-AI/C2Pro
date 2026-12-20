/** Test Suite ID: JV1-DEADLINE-ALERTS-API */
"use client";

import {
  useMutation,
  useMutationState,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import {
  getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey,
  getGetAlertHistoryApiV1AlertsAlertIdHistoryGetQueryKey,
} from "@/lib/api/generated/alerts/alerts";
import { friendlyError } from "@/lib/ui/user-messages";
import {
  deadlineQueryKey,
  getProjectDeadlines,
  patchDeadlineStatus,
  type ContractDeadlineListResponse,
  type ContractDeadlineResponse,
  type DeadlineStatus,
} from "@/lib/alerts/deadlines-api";
import { DeadlineAlerts } from "./DeadlineAlerts";
import { DeadlineAlertsPreview } from "./DeadlineAlertsPreview";
import {
  type DeadlineAlert,
  type DeadlineStatusChange,
  type UserState,
} from "./deadline-presentation";

const STATUS_FROM_UI: Record<UserState, DeadlineStatus> = {
  unvalidated: "unconfirmed",
  onTrack: "on_track",
  atRisk: "at_risk",
  fulfilled: "completed",
};
const STATUS_TO_UI = {
  on_track: "onTrack",
  at_risk: "atRisk",
  completed: "fulfilled",
} as const;

type Mutation = { deadlineId: string; change: DeadlineStatusChange };
type Props = { projectId: string; mode: "alerts" | "milestones" };

function toDeadlineAlert(
  projectId: string,
  row: ContractDeadlineResponse,
  pending?: Mutation,
): DeadlineAlert {
  const effective = pending ? STATUS_FROM_UI[pending.change.value] : row.status;
  const { evidence } = row;
  const params = new URLSearchParams({
    documentId: evidence.document_id,
    revisionId: evidence.revision_id,
    highlightId: evidence.clause_id,
    deadline: row.id,
  });
  const status: DeadlineAlert["status"] =
    effective !== "unconfirmed"
      ? {
          source: "user",
          value: STATUS_TO_UI[effective],
          comment: null,
        }
      : {
          source:
            row.proposal === "validated_by_c2pro"
              ? "c2pro"
              : row.proposal === "at_risk_by_schedule"
                ? "schedule"
                : "unvalidated",
        };
  return {
    id: row.id,
    alertId: row.alert_id,
    title: row.title,
    dueDate: row.due_date,
    daysRemaining: row.days_remaining,
    severity: effective === "completed" ? null : row.severity,
    unresolvedReason: row.unresolved_reason,
    status,
    evidence: {
      page: evidence.page,
      pageEnd: evidence.page_end,
      quote: evidence.quote,
      href: `/projects/${encodeURIComponent(projectId)}/evidence?${params.toString()}`,
    },
  };
}

function LiveProjectDeadlines({ projectId, mode }: Props) {
  const queryClient = useQueryClient();
  const queryKey = deadlineQueryKey(projectId);
  const mutationKey = [...queryKey, "status"] as const;
  const query = useQuery({
    queryKey,
    queryFn: ({ signal }) => getProjectDeadlines(projectId, signal),
    staleTime: 30_000,
    retry: false,
  });
  const { mutateAsync } = useMutation({
    mutationKey,
    mutationFn: ({ deadlineId, change }: Mutation) =>
      patchDeadlineStatus(projectId, deadlineId, {
        status: STATUS_FROM_UI[change.value],
        comment: change.comment,
      }),
    onSuccess: async (updated) => {
      await queryClient.cancelQueries({ queryKey, exact: true });
      queryClient.setQueryData<ContractDeadlineListResponse>(
        queryKey,
        (data) =>
          data
            ? {
                ...data,
                items: data.items.map((item) =>
                  item.id === updated.id ? updated : item,
                ),
              }
            : data,
      );
      void queryClient.invalidateQueries({
        queryKey: getGetAlertHistoryApiV1AlertsAlertIdHistoryGetQueryKey(
          updated.alert_id,
        ),
      });
      void queryClient.invalidateQueries({
        queryKey:
          getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey(
            projectId,
          ),
      });
    },
  });
  // Optimistic overlay, shared by both tabs. On error it disappears, revealing
  // server data without restoring a stale snapshot over another row's edit.
  const pending = useMutationState({
    filters: { mutationKey, exact: true, status: "pending" },
    select: (mutation) => mutation.state.variables as Mutation,
  });
  const pendingById = new Map(
    pending.map((entry) => [entry.deadlineId, entry]),
  );
  const editable = mode === "alerts";
  const heading = editable ? (
    <h2 className="text-lg font-semibold tracking-tight">Alertas de plazo</h2>
  ) : null;

  if (!query.data || !query.data.items.length)
    return (
      <div className="space-y-2">
        {heading}
        {query.isPending ? (
          <p role="status" className="text-sm text-muted-foreground">
            Cargando los plazos…
          </p>
        ) : query.isError ? (
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-sm text-destructive" role="alert">
              {friendlyError(query.error, "No se pudieron cargar los plazos")}
            </p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void query.refetch()}
              disabled={query.isFetching}
            >
              Reintentar
            </Button>
          </div>
        ) : (
          <p className="rounded-md border px-4 py-3 text-sm text-muted-foreground">
            No hay plazos contractuales para este proyecto.
          </p>
        )}
      </div>
    );

  return (
    <DeadlineAlerts
      alerts={query.data.items.map((item) =>
        toDeadlineAlert(projectId, item, pendingById.get(item.id)),
      )}
      mode={mode}
      onStatusChange={
        editable
          ? async (deadlineId, change) => {
              await mutateAsync({ deadlineId, change });
            }
          : undefined
      }
    />
  );
}

export function ProjectDeadlines(props: Props) {
  if (
    process.env.NODE_ENV === "development" &&
    process.env.NEXT_PUBLIC_PREVIEW_DEADLINE_ALERTS === "1"
  ) {
    return <DeadlineAlertsPreview key={props.projectId} mode={props.mode} />;
  }
  return <LiveProjectDeadlines key={props.projectId} {...props} />;
}
