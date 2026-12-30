"use client";

import { useAuth } from "@clerk/nextjs";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { useWBSTree, type WBSTreeItem } from "@/hooks/useWBSTree";
import { useGetMeApiV1AuthMeGet } from "@/lib/api/generated/authentication/authentication";
import type { CreateProcurementPackage } from "@/lib/api/generated/models";
import {
  createProcurementPackageApiV1ProjectsProjectIdProcurementPlanPackagesPost as savePackage,
  getReadProcurementPlanApiV1ProjectsProjectIdProcurementPlanGetQueryKey as planQueryKey,
  readProcurementPlanApiV1ProjectsProjectIdProcurementPlanGet as readPlan,
} from "@/lib/api/generated/procurement-plan/procurement-plan";
import { PackageEntry } from "./PackageEntry";
import { ProcurementCostsPanel } from "./ProcurementCostsPanel";
import { ProcurementCalendar } from "./ProcurementCalendar";
import { ProcurementMilestoneAlerts } from "./ProcurementMilestoneAlerts";
import { ProcurementPlanList } from "./ProcurementPlanList";

function flatten(nodes: WBSTreeItem[]): WBSTreeItem[] {
  return nodes.flatMap((node) => [node, ...flatten(node.children)]);
}

export function ProjectProcurementPlan({ projectId }: { projectId: string }) {
  const { isLoaded, userId, orgId } = useAuth();
  const scope = [orgId ?? null, userId ?? null, projectId] as const;
  return <ScopedPlan key={scope.join(":")} scope={scope} loaded={isLoaded} />;
}

function ScopedPlan({
  scope,
  loaded,
}: {
  scope: readonly [string | null, string | null, string];
  loaded: boolean;
}) {
  const [, userId, projectId] = scope;
  const ready = Boolean(loaded && userId);
  const queryKey = ["procurement-plan", ...scope];
  const client = useQueryClient();
  const result = useQuery({
    queryKey,
    enabled: ready,
    queryFn: ({ signal }) => readPlan(projectId, signal),
    retry: false,
  });
  const profile = useGetMeApiV1AuthMeGet({
    query: { queryKey: ["auth-me", scope[0], scope[1]], enabled: ready },
  });
  const user = profile.data?.user;
  const canEdit = Boolean(
    !profile.isError &&
    user?.is_active &&
    (user.role === "admin" || user.role === "user"),
  );
  const wbs = useWBSTree({
    projectId,
    enabled: Boolean(result.isSuccess && canEdit),
  });
  const [showForm, setShowForm] = useState(false);
  const [notice, setNotice] = useState("");
  // Qué paquete tiene abierto su detalle: su editor de importes se pinta dentro.
  // Varios detalles pueden estar abiertos a la vez: cerrar uno no cierra los demás.
  const [openPackageIds, setOpenPackageIds] = useState<string[]>([]);
  const mutation = useMutation({
    mutationFn: (body: CreateProcurementPackage) =>
      savePackage(projectId, body),
    onSuccess: async () => {
      setShowForm(false);
      setNotice("Paquete registrado.");
      // El plan se lee con dos claves distintas (la local y la del cliente generado):
      // se invalidan las dos o la lista sigue con el paquete de antes.
      await client.invalidateQueries({ queryKey });
      await client.invalidateQueries({ queryKey: planQueryKey(projectId) });
    },
  });
  const wbsHref = `/projects/${encodeURIComponent(projectId)}/wbs`;

  return (
    <section className="min-w-0 space-y-5" aria-labelledby="procurement-title">
      <header className="space-y-1">
        <h1
          id="procurement-title"
          className="text-2xl font-semibold tracking-tight"
        >
          Plan de compras
        </h1>
        <p className="text-sm text-muted-foreground">
          Paquetes del proyecto y componentes enlazados a la WBS aprobada.
        </p>
      </header>
      {!loaded || (ready && result.isPending) ? (
        <p role="status">Cargando el plan de compras…</p>
      ) : null}
      {loaded && !userId ? (
        <p role="status">Inicia sesión para consultar el plan de compras.</p>
      ) : null}
      {ready && result.isError ? (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-md border p-4"
        >
          <p>No se pudo cargar el plan de compras.</p>
          <Button
            type="button"
            variant="outline"
            onClick={() => void result.refetch()}
          >
            Reintentar
          </Button>
        </div>
      ) : null}
      {ready && result.isSuccess ? (
        <>
          <ProcurementMilestoneAlerts plan={result.data} />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-semibold">Paquetes</h2>
            {canEdit && wbs.authority?.approved && !showForm ? (
              <Button
                onClick={() => {
                  mutation.reset();
                  setNotice("");
                  setShowForm(true);
                }}
              >
                Nuevo paquete
              </Button>
            ) : null}
          </div>
          {canEdit && wbs.isError ? (
            <p role="alert">
              No se pudo comprobar la WBS aprobada.{" "}
              <Button variant="link" onClick={wbs.refetch}>
                Reintentar
              </Button>
            </p>
          ) : null}
          {canEdit && wbs.authority && !wbs.authority.approved ? (
            <p className="rounded-md border p-3 text-sm">
              Aprueba primero la WBS para registrar paquetes.{" "}
              <Link className="underline" href={wbsHref}>
                Abrir WBS
              </Link>
            </p>
          ) : null}
          {canEdit && showForm && wbs.authority?.approved ? (
            <PackageEntry
              key={`${scope.join(":")}:${wbs.authority.baseline_id ?? ""}`}
              nodes={flatten(wbs.items)}
              pending={mutation.isPending}
              failed={mutation.isError}
              onCancel={() => setShowForm(false)}
              onSave={mutation.mutate}
            />
          ) : null}
          {notice ? (
            <p role="status" className="text-sm font-medium">
              {notice}
            </p>
          ) : null}
          <ProcurementPlanList
            plan={result.data}
            onOpenPackage={(packageId, open) =>
              setOpenPackageIds((current) =>
                open ? [...new Set([...current, packageId])] : current.filter((id) => id !== packageId),
              )
            }
            statusContext={{
              projectId,
              asOf: result.data.as_of,
              cacheScope: JSON.stringify(scope),
              canEdit,
              refresh: () => client.invalidateQueries({ queryKey }),
            }}
          />
          <ProcurementCalendar plan={result.data} />
          <section className="min-w-0 space-y-5" aria-labelledby="procurement-costs-section">
            <h2 id="procurement-costs-section" className="text-lg font-semibold">
              Importes
            </h2>
            <ProcurementCostsPanel
              projectId={projectId}
              openPackageIds={openPackageIds}
              canEdit={canEdit}
            />
          </section>
        </>
      ) : null}
    </section>
  );
}
