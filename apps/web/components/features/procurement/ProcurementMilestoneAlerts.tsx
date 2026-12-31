"use client";

import { useId } from "react";
import type { ProcurementPlanView } from "@/lib/api/generated/models";

const DAY = new Intl.DateTimeFormat("es-ES", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});

const SEVERITY = {
  critical: ["Crítica", "bg-red-100 text-red-800"],
  high: ["Alta", "bg-amber-100 text-amber-900"],
  medium: ["Media", "bg-sky-100 text-sky-900"],
  low: ["Baja", "bg-slate-100 text-slate-700"],
} as const;

const BAND = {
  late: "Tarde",
  fair: "Justo",
  no_evidence: "Sin evidencia",
  on_time: "A tiempo",
  closed: "Cumplido",
} as const;

const RANK = { critical: 0, high: 1, medium: 2, low: 3 } as const;

type Severity = keyof typeof SEVERITY;
type Band = keyof typeof BAND;

export type MilestoneAlert = {
  package_id: string;
  package_reference: string;
  package_name: string;
  kind: string;
  title: string;
  due_date: string | null;
  /** El límite es un estimado del plan, no una fecha confirmada. */
  is_estimate: boolean;
  severity: Severity;
  band: Band;
  missing_reason: string | null;
};

function isSeverity(value: unknown): value is Severity {
  return typeof value === "string" && value in SEVERITY;
}

function isBand(value: unknown): value is Band {
  return typeof value === "string" && value in BAND;
}

function isAlert(value: unknown): value is MilestoneAlert {
  if (typeof value !== "object" || value === null) return false;
  const row = value as Record<string, unknown>;
  return (
    typeof row.package_id === "string" &&
    typeof row.package_reference === "string" &&
    typeof row.package_name === "string" &&
    typeof row.title === "string" &&
    (row.due_date === null || typeof row.due_date === "string") &&
    typeof row.is_estimate === "boolean" &&
    isSeverity(row.severity) &&
    isBand(row.band)
  );
}

/**
 * El plan ya trae las alertas que calcula su lectura. El cliente generado todavía no conoce
 * el campo (el documento OpenAPI se regenera en su propio commit), así que se lee de forma
 * defensiva: una respuesta sin el campo no añade nada y una forma desconocida se ignora en
 * lugar de mostrarse.
 */
export function milestoneAlerts(plan: ProcurementPlanView): MilestoneAlert[] {
  const raw = (plan as ProcurementPlanView & { milestone_alerts?: unknown })
    .milestone_alerts;
  if (!Array.isArray(raw)) return [];
  return raw.filter(isAlert).sort((a, b) => {
    const bySeverity = RANK[a.severity] - RANK[b.severity];
    if (bySeverity !== 0) return bySeverity;
    if (a.due_date !== b.due_date) {
      if (a.due_date === null) return 1;
      if (b.due_date === null) return -1;
      return a.due_date.localeCompare(b.due_date);
    }
    const byReference = a.package_reference.localeCompare(b.package_reference);
    return byReference !== 0 ? byReference : a.package_id.localeCompare(b.package_id);
  });
}

function reason(alert: MilestoneAlert) {
  switch (alert.band) {
    case "late":
      return "El límite ya pasó y el paquete no consta comprado.";
    case "fair":
      return "Queda menos de la ventana de su plazo y el paquete no consta comprado.";
    case "no_evidence":
      return `No se puede calcular: ${alert.missing_reason ?? "falta un dato del plan"}.`;
    case "closed":
      return "Hito cumplido.";
    default:
      return "Dentro de plazo.";
  }
}

export function ProcurementMilestoneAlerts({
  plan,
}: {
  plan: ProcurementPlanView;
}) {
  const titleId = useId();
  const alerts = milestoneAlerts(plan);

  return (
    <section className="min-w-0 space-y-3" aria-labelledby={titleId}>
      <h2 id={titleId} className="text-lg font-semibold tracking-tight">
        Alertas de compras
      </h2>
      <p className="text-sm text-muted-foreground">
        Hitos del plan con su fecha límite: lo que está justo, lo que ya se ha pasado y lo que
        no se puede calcular. Se calculan al leer el plan y no cambian la Salud ni los plazos
        del contrato.
      </p>
      {alerts.length === 0 ? (
        <p className="text-sm text-muted-foreground" role="status">
          Sin alertas de compras.
        </p>
      ) : (
        <ul className="min-w-0 space-y-2" aria-label="Alertas de compras">
          {alerts.map((alert) => (
            <li
              key={`${alert.package_id}:${alert.kind}`}
              className="min-w-0 rounded-md border border-slate-200 px-3 py-2"
            >
              <div className="flex min-w-0 flex-wrap items-baseline gap-2">
                <span
                  className={`rounded-full px-2 py-0.5 text-xs font-medium ${SEVERITY[alert.severity][1]}`}
                >
                  {SEVERITY[alert.severity][0]}
                </span>
                <span className="text-sm font-medium">
                  {alert.package_reference} · {alert.package_name}
                </span>
                <span className="text-sm text-muted-foreground">{alert.title}</span>
                {alert.due_date ? (
                  <span className="ml-auto flex items-baseline gap-2">
                    {alert.is_estimate ? (
                      <span className="rounded-full bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-900">
                        estimado
                      </span>
                    ) : null}
                    <time
                      className="text-sm tabular-nums"
                      dateTime={alert.due_date}
                    >
                      {DAY.format(new Date(`${alert.due_date}T00:00:00Z`))}
                    </time>
                  </span>
                ) : null}
              </div>
              <p className="mt-1 text-xs text-muted-foreground">
                {BAND[alert.band]}. {reason(alert)}
              </p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
