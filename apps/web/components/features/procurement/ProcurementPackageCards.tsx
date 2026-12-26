import { ProcurementNeedDate } from "./ProcurementNeedDate";
import { ProcurementPackageStatus } from "./ProcurementPackageStatus";
import type {
  PackageSourcingStrategy,
  ProcurementPackageView,
} from "@/lib/api/generated/models";

export const SOURCING_LABELS: Record<PackageSourcingStrategy, string> = {
  own_supply: "Suministro propio",
  subcontract_with_supply: "Subcontrata con suministro",
  subcontract_installation_only: "Subcontrata solo montaje",
};

export function ProcurementPackageCards({
  packages,
  statusContext,
}: {
  packages: ProcurementPackageView[];
  statusContext: {
    projectId: string;
    asOf: string;
    cacheScope: string;
    canEdit: boolean;
    refresh: () => Promise<unknown>;
  };
}) {
  if (!packages.length) {
    return (
      <p className="rounded-lg border border-dashed p-5 text-sm text-muted-foreground">
        No hay paquetes registrados en este proyecto.
      </p>
    );
  }
  return (
    <ul className="grid gap-4 lg:grid-cols-2" aria-label="Paquetes de compra">
      {packages.map((item) => (
        <li key={item.id} className="min-w-0">
          <article
            aria-label={`${item.reference}: ${item.name}`}
            className="h-full space-y-4 rounded-lg border bg-card p-4 md:p-5"
          >
            <header className="space-y-1">
              <p className="break-words text-xs font-semibold text-muted-foreground">
                {item.reference}
              </p>
              <h3 className="break-words text-lg font-semibold">{item.name}</h3>
            </header>
            <dl className="grid gap-3 rounded-md bg-muted/40 p-3 text-sm sm:grid-cols-2">
              <div className="min-w-0">
                <dt className="text-xs font-medium text-muted-foreground">
                  Nodo WBS aprobado
                </dt>
                <dd className="break-words font-medium">
                  {item.wbs.code} · {item.wbs.name}
                </dd>
                <dd className="text-xs text-muted-foreground">
                  Línea base {item.wbs.baseline_no}
                </dd>
              </div>
              <div className="min-w-0">
                <dt className="text-xs font-medium text-muted-foreground">
                  Incoterm 2020
                </dt>
                <dd className="break-words">
                  {item.incoterm
                    ? `${item.incoterm.code} · ${item.incoterm.place}`
                    : "Sin informar"}
                </dd>
              </div>
            </dl>
            <ProcurementPackageStatus item={item} {...statusContext} />
            <ProcurementNeedDate
              key={`${item.id}:${item.wbs.baseline_id}:${item.wbs.node_id}`}
              projectId={statusContext.projectId}
              packageId={item.id}
              cacheScope={statusContext.cacheScope}
            />
            <div>
              <h4 className="mb-1 text-sm font-semibold">Componentes</h4>
              {!item.components.length ? (
                <p className="text-sm text-muted-foreground">
                  Sin componentes registrados.
                </p>
              ) : (
                <ul className="divide-y text-sm">
                  {item.components.map((component) => (
                    <li
                      key={component.id}
                      className="grid items-baseline gap-x-3 gap-y-0.5 py-2 md:grid-cols-[minmax(0,1fr)_auto]"
                    >
                      <span className="min-w-0 break-words font-medium">
                        {component.reference} · {component.name}
                      </span>
                      <span className="text-xs text-muted-foreground">
                        {SOURCING_LABELS[component.strategy]}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </article>
        </li>
      ))}
    </ul>
  );
}
