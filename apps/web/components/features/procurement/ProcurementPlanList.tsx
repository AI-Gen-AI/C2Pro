"use client";

import { useId, useState } from "react";
import type {
  ProcurementPackageView,
  ProcurementPlanView,
  PurchaseCoverageView,
  PurchaseDeadlineView,
} from "@/lib/api/generated/models";
import { ProcurementNeedDate } from "./ProcurementNeedDate";
import { ProcurementPackageActivityLink } from "./ProcurementPackageActivityLink";
import { ProcurementPackageCriticality } from "./ProcurementPackageCriticality";
import { SOURCING_LABELS } from "./procurement-labels";
import {
  PROCUREMENT_STATUS_LABELS,
  ProcurementPackageStatus,
} from "./ProcurementPackageStatus";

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
const COVERAGE = {
  covered: "Cubierto",
  partial: "Parcial",
  in_progress: "En curso",
  pending: "Pendiente",
  no_purchases: "Sin compras",
} as const;
const GRID =
  "grid min-w-0 gap-2 sm:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,.55fr)] sm:gap-3";

/**
 * El contrato regenerado añadirá `is_estimate` a `PurchaseDeadlineView`. Hasta que llegue, se
 * lee de forma opcional: la pantalla ya marca el límite estimado sin tocar tipos generados.
 */
function isEstimatedLimit(deadline: PurchaseDeadlineView | undefined): boolean {
  return (
    (deadline as { is_estimate?: boolean } | undefined)?.is_estimate === true
  );
}

type StatusContext = {
  projectId: string;
  asOf: string;
  cacheScope: string;
  canEdit: boolean;
  refresh: () => Promise<unknown>;
};

function TimeStamp({ date }: { date: string }) {
  return (
    <time dateTime={date}>{DAY.format(new Date(`${date}T00:00:00Z`))}</time>
  );
}

function remaining(days: number | null | undefined) {
  if (days == null) return "";
  if (days === 0) return "Hoy";
  const count = Math.abs(days);
  return `${days < 0 ? "Hace" : count === 1 ? "Queda" : "Quedan"} ${count} ${count === 1 ? "día" : "días"}`;
}

function PackageDetails({
  item,
  context,
  onOpenPackage,
}: {
  item: ProcurementPackageView;
  context: StatusContext;
  onOpenPackage?: (packageId: string, open: boolean) => void;
}) {
  const [loaded, setLoaded] = useState(false);
  return (
    <details
      className="mt-2"
      onToggle={(event) => {
        if (event.currentTarget.open) setLoaded(true);
        // Quien monta el detalle decide qué enseña al abrir el paquete: aquí solo se avisa.
        onOpenPackage?.(item.id, event.currentTarget.open);
      }}
    >
      <summary className="w-fit cursor-pointer text-sm font-medium underline">
        Detalle de {item.reference}
      </summary>
      {loaded && (
        <div className="space-y-3 pt-3">
          <p className="text-sm text-muted-foreground">
            Línea base {item.wbs.baseline_no}
          </p>
          <p className="break-words text-sm">
            Incoterm 2020:{" "}
            {item.incoterm
              ? `${item.incoterm.code} · ${item.incoterm.place}`
              : "Sin informar"}
          </p>
          <ProcurementPackageStatus item={item} {...context} />
          <ProcurementNeedDate
            key={`${item.id}:${item.wbs.baseline_id}:${item.wbs.node_id}`}
            projectId={context.projectId}
            packageId={item.id}
            cacheScope={context.cacheScope}
          />
          <ProcurementPackageActivityLink
            item={item}
            projectId={context.projectId}
            canEdit={context.canEdit}
            refresh={context.refresh}
          />
          <ProcurementPackageCriticality
            item={item}
            projectId={context.projectId}
            canEdit={context.canEdit}
            refresh={context.refresh}
          />
          <h4 className="text-sm font-semibold">Componentes</h4>
          {!item.components.length ? (
            <p className="text-sm text-muted-foreground">
              Sin componentes registrados.
            </p>
          ) : (
            <ul className="divide-y text-sm">
              {item.components.map((component) => (
                <li key={component.id} className="break-words py-2">
                  <span className="font-medium">
                    {component.reference} · {component.name}
                  </span>
                  <span className="block text-xs text-muted-foreground">
                    {SOURCING_LABELS[component.strategy]}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </details>
  );
}

function CoverageRow({
  node,
  deadlines,
  packages,
}: {
  node: PurchaseCoverageView;
  deadlines: Map<string, PurchaseDeadlineView>;
  packages: Map<string, ProcurementPackageView>;
}) {
  const first = node.first_open_package_id
    ? deadlines.get(node.first_open_package_id)
    : undefined;
  const reference = first
    ? packages.get(first.package_id)?.reference
    : undefined;
  const overdue = (first?.days_remaining ?? 0) < 0;
  const estimated = isEstimatedLimit(first);
  return (
    <details
      className="min-w-0 px-3 py-2 text-sm"
      style={{
        paddingInlineStart: `${0.75 + Math.min(node.depth, 4) * 0.75}rem`,
      }}
    >
      <summary className="cursor-pointer break-words">
        <span className="font-medium">
          {node.code} · {node.name}
        </span>{" "}
        <span
          className={`inline-block rounded px-2 py-0.5 text-xs ${node.state === "in_progress" ? "bg-blue-100 text-blue-900" : "bg-muted"}`}
        >
          {node.state ? COVERAGE[node.state] : "Falta verificar la compra"}
        </span>
      </summary>
      <div className="mt-2 space-y-1 pl-3">
        {first?.buy_by && reference ? (
          <p
            className={
              overdue && !estimated
                ? "font-semibold text-red-800"
                : "text-muted-foreground"
            }
          >
            {overdue && !estimated ? "Vencido" : "Próximo límite"}:{" "}
            <TimeStamp date={first.buy_by} /> ({reference})
            {estimated ? (
              <span className="ml-1 rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-900">
                Estimado
              </span>
            ) : null}{" "}
            · {remaining(first.days_remaining)}
          </p>
        ) : node.outstanding_package_ids.length > 0 ? (
          <p className="text-muted-foreground">
            Sin fecha confirmada para los paquetes que faltan.
          </p>
        ) : null}
        {node.outstanding_package_ids.length > 0 ? (
          <ul className="list-inside list-disc">
            {node.outstanding_package_ids.map((id) => {
              const item = packages.get(id);
              const date = deadlines.get(id)?.buy_by;
              return item ? (
                <li key={id} className="break-words">
                  {item.reference} · {item.name}{" "}
                  {date ? (
                    <>
                      <TimeStamp date={date} />
                      {isEstimatedLimit(deadlines.get(id)) ? (
                        <span className="ml-1 rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-900">
                          Estimado
                        </span>
                      ) : null}
                      {remaining(deadlines.get(id)?.days_remaining)
                        ? ` (${remaining(deadlines.get(id)?.days_remaining)})`
                        : null}
                    </>
                  ) : (
                    "· Sin fecha confirmada"
                  )}
                </li>
              ) : null;
            })}
          </ul>
        ) : (
          <p className="text-muted-foreground">
            No quedan paquetes por comprar en esta rama.
          </p>
        )}
      </div>
    </details>
  );
}

export function ProcurementPlanList({
  plan,
  statusContext,
  onOpenPackage,
}: {
  plan: ProcurementPlanView;
  statusContext: StatusContext;
  onOpenPackage?: (packageId: string, open: boolean) => void;
}) {
  const [filter, setFilter] = useState("");
  const [coverageOpen, setCoverageOpen] = useState(false);
  const panelId = useId();
  const coverage = plan.coverage ?? [];
  const deadlines = new Map(
    (plan.deadlines ?? []).map((item) => [item.package_id, item]),
  );
  const packages = new Map(plan.packages.map((item) => [item.id, item]));
  const filtered = coverage.find((node) => node.node_id === filter);
  const members = filtered ? new Set(filtered.package_ids) : undefined;
  const visible = members
    ? plan.packages.filter((item) => members.has(item.id))
    : plan.packages;

  return (
    <div className="space-y-4">
      {coverage.length ? (
        <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
          <label className="grid gap-1 text-sm font-medium">
            Filtrar por WBS aprobada
            <select
              value={filtered?.node_id ?? ""}
              onChange={(event) => setFilter(event.target.value)}
              className="min-w-0 max-w-full rounded-md border bg-card p-2"
            >
              <option value="">Todas las ramas</option>
              {coverage.map((node) => (
                <option key={node.node_id} value={node.node_id}>
                  {node.code} · {node.name}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="rounded-md border px-3 py-2 text-sm"
            aria-expanded={coverageOpen}
            aria-controls={coverageOpen ? panelId : undefined}
            onClick={() => setCoverageOpen(!coverageOpen)}
          >
            {coverageOpen ? "Ocultar" : "Ver"} cobertura por WBS
          </button>
        </div>
      ) : null}
      {!visible.length ? (
        <p className="rounded-lg border border-dashed p-5 text-sm text-muted-foreground">
          {filtered
            ? "No hay paquetes para esta rama."
            : "No hay paquetes registrados en este proyecto."}
        </p>
      ) : (
        <>
          <div
            className={`${GRID} hidden rounded-md bg-muted/60 px-3 py-2 text-xs font-semibold sm:grid`}
            aria-hidden="true"
          >
            <span>Paquete / nodo WBS</span>
            <span>Comprar antes de</span>
            <span>Estado de compra</span>
            <span>Plazo</span>
          </div>
          <ul
            className="divide-y rounded-lg border bg-card"
            aria-label="Paquetes de compra"
          >
            {visible.map((item) => {
              const deadline = deadlines.get(item.id);
              const appearance = deadline?.band ? BAND[deadline.band] : null;
              return (
                <li key={item.id} className="min-w-0 px-3 py-3">
                  <article aria-label={`${item.reference}: ${item.name}`}>
                    <dl className={GRID}>
                      <div className="min-w-0 break-words">
                        <dt className="sr-only">Paquete / nodo WBS</dt>
                        <dd>
                          <span className="font-medium">
                            {item.reference} · {item.name}
                          </span>
                          <p className="text-xs text-muted-foreground">
                            {item.wbs.code} · {item.wbs.name}
                          </p>
                        </dd>
                      </div>
                      <div className="min-w-0 text-sm">
                        <dt className="text-xs text-muted-foreground sm:sr-only">
                          Comprar antes de
                        </dt>
                        <dd>
                          {deadline?.buy_by ? (
                            <>
                              <TimeStamp date={deadline.buy_by} />
                              {isEstimatedLimit(deadline) ? (
                                <span className="ml-1 rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-900">
                                  Estimado
                                </span>
                              ) : null}
                              <p className="text-xs text-muted-foreground">
                                {isEstimatedLimit(deadline)
                                  ? "Fecha estimada por C2Pro, sin confirmar. " +
                                    remaining(deadline.days_remaining)
                                  : remaining(deadline.days_remaining)}
                              </p>
                            </>
                          ) : (
                            <>
                              <span>Sin fecha confirmada</span>
                              <p className="text-xs text-muted-foreground">
                                No consta una fecha límite confirmada en el
                                plan.
                              </p>
                            </>
                          )}
                        </dd>
                      </div>
                      <div className="text-sm">
                        <dt className="text-xs text-muted-foreground sm:sr-only">
                          Estado de compra
                        </dt>
                        <dd>
                          {item.current_status
                            ? PROCUREMENT_STATUS_LABELS[
                                item.current_status.status
                              ]
                            : "Sin estado registrado"}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-xs text-muted-foreground sm:sr-only">
                          Plazo
                        </dt>
                        <dd>
                          <span
                            className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${appearance?.[1] ?? "bg-muted text-muted-foreground"}`}
                          >
                            {appearance?.[0] ??
                              (deadline?.purchased
                                ? "No aplica"
                                : "Sin evaluar")}
                          </span>
                        </dd>
                      </div>
                    </dl>
                    <PackageDetails
                      item={item}
                      context={statusContext}
                      onOpenPackage={onOpenPackage}
                    />
                  </article>
                </li>
              );
            })}
          </ul>
        </>
      )}
      {coverageOpen && coverage.length ? (
        <section
          id={panelId}
          className="space-y-2"
          aria-labelledby={`${panelId}-heading`}
        >
          <h3 id={`${panelId}-heading`} className="font-semibold">
            Cobertura por WBS
          </h3>
          <p className="text-xs text-muted-foreground">
            Un estado por nodo. Abre un nodo para ver los paquetes que faltan.
          </p>
          <div className="divide-y rounded-lg border bg-card">
            {coverage.map((node) => (
              <CoverageRow
                key={node.node_id}
                node={node}
                deadlines={deadlines}
                packages={packages}
              />
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}
