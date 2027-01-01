"use client";

import { useId, useState } from "react";
import type {
  ProcurementPackageView,
  ProcurementPlanView,
  PurchaseDeadlineView,
} from "@/lib/api/generated/models";

const DAY = new Intl.DateTimeFormat("es-ES", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});
const BAND = {
  late: ["Tarde", "bg-red-100 text-red-800"],
  tight: ["Justo", "bg-amber-100 text-amber-900"],
  on_time: ["A tiempo", "bg-emerald-100 text-emerald-900"],
} as const;
const HORIZONS = [30, 60, 90] as const;
type Horizon = (typeof HORIZONS)[number];

export type CalendarEntry = {
  deadline: PurchaseDeadlineView;
  package: ProcurementPackageView;
};

/**
 * Calendar windows come only from the purchasing projection the API already
 * returns: today counts, overdue does not, purchased packages never show up.
 * The windows are cumulative (30 inside 60 inside 90).
 */
export function calendarBuckets(plan: ProcurementPlanView): Record<Horizon, CalendarEntry[]> {
  const packages = new Map(plan.packages.map((item) => [item.id, item]));
  const upcoming = plan.deadlines
    .filter(
      (deadline) =>
        !deadline.purchased &&
        deadline.days_remaining != null &&
        deadline.days_remaining >= 0 &&
        deadline.days_remaining <= 90 &&
        deadline.buy_by != null,
    )
    .map((deadline) => ({ deadline, package: packages.get(deadline.package_id) }))
    .filter((entry): entry is CalendarEntry => entry.package != null)
    .sort((a, b) => {
      const byDays = (a.deadline.days_remaining ?? 0) - (b.deadline.days_remaining ?? 0);
      if (byDays !== 0) return byDays;
      const byReference = a.package.reference.localeCompare(b.package.reference);
      return byReference !== 0 ? byReference : a.package.id.localeCompare(b.package.id);
    });

  const through = (days: Horizon) =>
    upcoming.filter((entry) => (entry.deadline.days_remaining ?? 0) <= days);

  return {
    30: through(30),
    60: through(60),
    90: through(90),
  };
}

export function unconfirmedDeadlines(plan: ProcurementPlanView): number {
  return plan.deadlines.filter(
    (deadline) => !deadline.purchased && deadline.missing_reason === "timing_not_confirmed",
  ).length;
}

export function ProcurementCalendar({ plan }: { plan: ProcurementPlanView }) {
  const [horizon, setHorizon] = useState<Horizon>(30);
  const titleId = useId();
  const buckets = calendarBuckets(plan);
  const entries = buckets[horizon];
  const unconfirmed = unconfirmedDeadlines(plan);

  return (
    <section className="min-w-0 space-y-3" aria-labelledby={titleId}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id={titleId} className="text-lg font-semibold tracking-tight">
          Calendario de compras
        </h2>
        <div className="flex gap-1" role="tablist" aria-label="Horizonte del calendario">
          {HORIZONS.map((days) => (
            <button
              key={days}
              type="button"
              role="tab"
              aria-selected={horizon === days}
              className={`rounded-md px-2 py-1 text-sm ${
                horizon === days
                  ? "bg-slate-900 text-white"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200"
              }`}
              onClick={() => setHorizon(days)}
            >
              {days} días
            </button>
          ))}
        </div>
      </div>
      <p className="text-sm text-muted-foreground">
        Paquetes sin comprar con límite dentro de los próximos {horizon} días. Se cuenta desde la
        proyección del plan, sin recalcular fechas aquí.
      </p>
      {entries.length === 0 ? (
        <p className="text-sm text-muted-foreground" role="status">
          Nada que comprar en los próximos {horizon} días.
        </p>
      ) : (
        <ul className="min-w-0 space-y-2" aria-label={`Compras previstas en ${horizon} días`}>
          {entries.map(({ deadline, package: item }) => {
            const band = deadline.band ? BAND[deadline.band] : null;
            return (
              <li
                key={item.id}
                className="flex min-w-0 flex-wrap items-baseline gap-2 rounded-md border border-slate-200 px-3 py-2"
              >
                <span className="text-sm font-medium">{item.reference}</span>
                <span className="min-w-0 flex-1 truncate text-sm text-muted-foreground">
                  {item.name}
                </span>
                {deadline.buy_by ? (
                  <time
                    className="text-sm tabular-nums"
                    dateTime={deadline.buy_by}
                  >
                    {DAY.format(new Date(`${deadline.buy_by}T00:00:00Z`))}
                  </time>
                ) : null}
                {(deadline as { is_estimate?: boolean }).is_estimate === true ? (
                  <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-900">
                    Estimado
                  </span>
                ) : null}
                {band ? (
                  <span className={`rounded-full px-2 py-0.5 text-xs ${band[1]}`}>{band[0]}</span>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
      {unconfirmed > 0 ? (
        <p className="text-sm text-amber-900">
          {unconfirmed === 1
            ? "1 paquete sin plazo confirmado: no entra en el calendario."
            : `${unconfirmed} paquetes sin plazo confirmado: no entran en el calendario.`}
        </p>
      ) : null}
    </section>
  );
}
