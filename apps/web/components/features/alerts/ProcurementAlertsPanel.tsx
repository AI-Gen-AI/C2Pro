import { useId } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { severityToToken } from "@/lib/ui/severity-tokens";
import { calendarDate } from "./deadline-presentation";

export type ProcurementAlertRow = {
  id: string;
  packageName: string;
  milestone: "request_offers" | "award" | "buy_before" | "arrival";
  dueDate: string;
  activityName: string | null;
  band: "tight" | "late" | "on_time" | null;
  severity: "medium" | "high" | "critical";
  arrivalConflict?: {
    date: string;
    origin: "forecast" | "supplier_confirmed";
  };
};

type PanelState =
  | { kind: "loading" }
  | { kind: "error"; retry: () => void }
  | {
      kind: "ready";
      alerts: readonly ProcurementAlertRow[];
      hasUnverifiedPackages: boolean;
    };

const milestoneLabels: Record<ProcurementAlertRow["milestone"], string> = {
  request_offers: "Pedir ofertas antes de",
  award: "Adjudicar antes de",
  buy_before: "Comprar antes de",
  arrival: "Fecha necesaria en obra",
};

const severityOrder = { critical: 0, high: 1, medium: 2 } as const;

function compareAlerts(a: ProcurementAlertRow, b: ProcurementAlertRow) {
  return (
    severityOrder[a.severity] - severityOrder[b.severity] ||
    a.dueDate.localeCompare(b.dueDate) ||
    a.packageName.localeCompare(b.packageName, "es-ES")
  );
}

const dateFormatter = new Intl.DateTimeFormat("es-ES", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  timeZone: "UTC",
});

function ShortDate({ value }: { value: string }) {
  const date = calendarDate(value);
  return date ? (
    <time dateTime={value}>{dateFormatter.format(date)}</time>
  ) : (
    "Fecha no disponible"
  );
}

function PurchaseAlertCard({ alert }: { alert: ProcurementAlertRow }) {
  const headingId = useId();
  const label =
    alert.band === "late"
      ? "Tarde"
      : alert.band === "tight"
        ? "Justo"
        : "En riesgo";
  return (
    <article aria-labelledby={headingId} className="h-full">
      <Card className="h-full space-y-3 p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <h3
            id={headingId}
            className="min-w-0 break-words text-base font-semibold"
          >
            {alert.packageName}
          </h3>
          <Badge variant="outline" className={severityToToken(alert.severity)}>
            {label}
          </Badge>
        </div>
        <dl className="space-y-2 text-sm">
          <div className="flex flex-wrap gap-x-2">
            <dt className="text-muted-foreground">
              {milestoneLabels[alert.milestone]}
            </dt>
            <dd className="font-medium tabular-nums">
              <ShortDate value={alert.dueDate} />
            </dd>
          </div>
          {alert.activityName ? (
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-muted-foreground">Actividad enlazada</dt>
              <dd className="min-w-0 break-words">{alert.activityName}</dd>
            </div>
          ) : null}
          {alert.milestone === "arrival" && alert.arrivalConflict ? (
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-muted-foreground">
                {alert.arrivalConflict.origin === "forecast"
                  ? "Llegada prevista"
                  : "Llegada confirmada por el proveedor"}
              </dt>
              <dd className="font-medium tabular-nums">
                <ShortDate value={alert.arrivalConflict.date} />
              </dd>
            </div>
          ) : null}
        </dl>
        {alert.milestone === "arrival" && alert.arrivalConflict ? (
          <p className="text-xs text-muted-foreground">
            Esta fecha no confirma la recepción en obra.
          </p>
        ) : null}
      </Card>
    </article>
  );
}

/** Present assessed alerts only; the API, not the browser, owns dates and bands. */
export function ProcurementAlertsPanel({ state }: { state: PanelState }) {
  const titleId = useId();
  return (
    <section aria-labelledby={titleId} className="space-y-4">
      <header className="space-y-1">
        <h2 id={titleId} className="text-xl font-semibold">
          Alertas de compras
        </h2>
        <p className="text-sm text-muted-foreground">
          Límites de compra y fechas necesarias en obra.
        </p>
      </header>
      {state.kind === "loading" ? (
        <p role="status">Comprobando las fechas del plan de compras…</p>
      ) : null}
      {state.kind === "error" ? (
        <div
          className="flex flex-wrap items-center gap-3 rounded-md border p-4"
          role="alert"
        >
          <p>No se pudieron cargar las alertas de compras.</p>
          <Button variant="outline" type="button" onClick={state.retry}>
            Reintentar
          </Button>
        </div>
      ) : null}
      {state.kind === "ready" ? (
        <>
          {state.hasUnverifiedPackages ? (
            <p className="rounded-md border bg-muted/40 p-3 text-sm">
              Hay paquetes sin fechas o plazos verificados. Revisa su ficha en
              el plan de compras.
            </p>
          ) : null}
          {state.alerts.length ? (
            <ul className="grid gap-3 lg:grid-cols-2">
              {[...state.alerts].sort(compareAlerts).map((alert) => (
                <li key={alert.id} className="min-w-0">
                  <PurchaseAlertCard alert={alert} />
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-muted-foreground">
              {state.hasUnverifiedPackages
                ? "Sin avisos para los plazos que se han podido comprobar."
                : "No hay alertas de compras activas."}
            </p>
          )}
        </>
      ) : null}
    </section>
  );
}
