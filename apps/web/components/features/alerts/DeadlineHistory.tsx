/** Test Suite ID: JV1-DEADLINE-ALERTS-API */
"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  getAlertHistoryApiV1AlertsAlertIdHistoryGet,
  getGetAlertHistoryApiV1AlertsAlertIdHistoryGetQueryKey,
} from "@/lib/api/generated/alerts/alerts";
import { Button } from "@/components/ui/button";
import {
  calendarDate,
  DateLabel,
  type DeadlineEscalation,
  SEVERITY_LABELS,
} from "./deadline-presentation";
import type { AlertSeverity } from "@/lib/alerts/deadlines-api";

function severity(value: unknown): AlertSeverity | null | undefined {
  if (value === null) return null;
  if (
    value === "critical" ||
    value === "high" ||
    value === "medium" ||
    value === "low"
  )
    return value;
}

function describeTransition({ from, to }: DeadlineEscalation) {
  return from && to
    ? `De ${SEVERITY_LABELS[from]} a ${SEVERITY_LABELS[to]}`
    : to
      ? `Gravedad inicial: ${SEVERITY_LABELS[to]}`
      : from
        ? `De ${SEVERITY_LABELS[from]} a sin gravedad temporal`
        : "Sin gravedad temporal";
}

function HistoryList({ events }: { events: readonly DeadlineEscalation[] }) {
  if (!events.length)
    return (
      <p className="mt-2 text-xs text-muted-foreground">
        No hay cambios de gravedad registrados.
      </p>
    );
  return (
    <ol className="mt-3 space-y-2 border-l pl-3 text-xs text-muted-foreground">
      {[...events]
        .sort(
          (a, b) =>
            b.date.localeCompare(a.date) ||
            (b.timestamp ?? "").localeCompare(a.timestamp ?? ""),
        )
        .map((event) => (
          <li key={event.id} className="flex flex-wrap gap-x-3 gap-y-0.5">
            <DateLabel value={event.date} />
            <span>{describeTransition(event)}</span>
          </li>
        ))}
    </ol>
  );
}

function LiveHistory({ alertId }: { alertId: string }) {
  const query = useQuery({
    queryKey: getGetAlertHistoryApiV1AlertsAlertIdHistoryGetQueryKey(alertId),
    queryFn: ({ signal }) =>
      getAlertHistoryApiV1AlertsAlertIdHistoryGet(alertId, signal),
    retry: false,
  });
  if (query.isPending)
    return (
      <p role="status" className="mt-2 text-xs text-muted-foreground">
        Cargando historial…
      </p>
    );
  if (query.isError)
    return (
      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
        <p role="alert">No se pudo cargar el historial.</p>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => void query.refetch()}
        >
          Reintentar historial
        </Button>
      </div>
    );
  const events = query.data.items.flatMap(
    (item, index): DeadlineEscalation[] => {
      if (
        item.event_type !== "severity" ||
        typeof item.as_of !== "string" ||
        !calendarDate(item.as_of)
      )
        return [];
      const from = severity(item.from);
      const to = severity(item.to);
      if (from === undefined || to === undefined || from === to) return [];
      return [
        {
          id: `${item.as_of}-${index}`,
          date: item.as_of,
          from,
          to,
          timestamp:
            typeof item.timestamp === "string" ? item.timestamp : undefined,
        },
      ];
    },
  );
  return <HistoryList events={events} />;
}

export function DeadlineHistory({
  alertId,
  escalations,
}: {
  alertId?: string;
  escalations?: readonly DeadlineEscalation[];
}) {
  const [open, setOpen] = useState(false);
  return (
    <details
      className="border-t px-4 py-3 text-sm sm:px-5"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="cursor-pointer font-medium">
        Historial de escalado
      </summary>
      {alertId ? (
        open ? (
          <LiveHistory alertId={alertId} />
        ) : null
      ) : (
        <HistoryList events={escalations ?? []} />
      )}
    </details>
  );
}
