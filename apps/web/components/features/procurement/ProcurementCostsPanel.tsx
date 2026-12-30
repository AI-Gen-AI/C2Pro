"use client";

/**
 * Cableado de la pantalla de importes con el cliente generado del plan de compras.
 *
 * La presentación vive en `ProcurementPackageCosts`; aquí solo se lee el plan y se mandan
 * las tres mutaciones (importe comprado, enlazar línea de coste y desenlazar). Nada de
 * estado inventado: lo que no llega del plan se queda «sin dato».
 */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  getReadPackageCostsApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsGetQueryKey,
  getReadPackageCostsApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsGetQueryOptions,
  getReadProcurementPlanApiV1ProjectsProjectIdProcurementPlanGetQueryKey,
  useLinkPackageCostLineApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsPost,
  useReadProcurementPlanApiV1ProjectsProjectIdProcurementPlanGet,
  useSetPackageAmountApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdAmountPut,
  useUnlinkPackageCostLineApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsItemCodeDelete,
} from "@/lib/api/generated/procurement-plan/procurement-plan";
import {
  PackageCostsEditor,
  ProcurementCostsTable,
  type CostLine,
  type CostsByNode,
  type CostsByPackage,
  type Money,
  type PackageCosts,
} from "./ProcurementPackageCosts";

type GeneratedCosts = {
  currency: string;
  contracted?: string | null;
  forecast?: string | null;
  purchased?: string | null;
  variance_vs_forecast?: string | null;
  margin_vs_contracted?: string | null;
  unbudgeted_cost?: string | null;
};

/** Una línea del detalle del paquete, tal como la devuelve el generado. */
type GeneratedLine = {
  item_code: string;
  parent_item_code?: string | null;
  amount: string;
  currency?: string | null;
};

/** El cliente generado deja los importes opcionales; la pantalla los quiere con `null`. */
function toCosts(row: GeneratedCosts, lines?: readonly GeneratedLine[]): PackageCosts {
  const money = (value: string | null | undefined): Money | null => value ?? null;
  return {
    currency: row.currency,
    contracted: money(row.contracted),
    forecast: money(row.forecast),
    purchased: money(row.purchased),
    variance_vs_forecast: money(row.variance_vs_forecast),
    margin_vs_contracted: money(row.margin_vs_contracted),
    unbudgeted_cost: money(row.unbudgeted_cost),
    // Las líneas solo llegan del detalle del paquete abierto; el plan no las trae.
    lines: lines?.map(
      (line): CostLine => ({
        item_code: line.item_code,
        parent_item_code: line.parent_item_code ?? null,
        amount: line.amount,
        currency: line.currency ?? null,
      }),
    ),
  };
}

export function ProcurementCostsPanel({
  projectId,
  openPackageId,
  canEdit = true,
}: Readonly<{ projectId: string; openPackageId?: string | null; canEdit?: boolean }>) {
  const queryClient = useQueryClient();
  const plan = useReadProcurementPlanApiV1ProjectsProjectIdProcurementPlanGet(projectId, {
    query: { enabled: Boolean(projectId) },
  });
  // El plan no trae las líneas de coste: se piden al abrir el paquete.
  const openCosts = useQuery(
    getReadPackageCostsApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsGetQueryOptions(
      projectId,
      openPackageId ?? "",
      { query: { enabled: Boolean(projectId && openPackageId) } },
    ),
  );
  const [pending, setPending] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);

  const refresh = async () => {
    await queryClient.invalidateQueries({
      queryKey: getReadProcurementPlanApiV1ProjectsProjectIdProcurementPlanGetQueryKey(projectId),
    });
    if (openPackageId) {
      await queryClient.invalidateQueries({
        queryKey:
          getReadPackageCostsApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsGetQueryKey(
            projectId,
            openPackageId,
          ),
      });
    }
  };

  // Los avisos de «guardando» y «falló» van como opciones de la mutación, no dentro de
  // las variables: dentro viajarían al cuerpo de la petición y no se ejecutarían nunca.
  const settle = (packageId: string) => ({
    onMutate: () => {
      setPending(packageId);
      setFailed(null);
    },
    onError: () => setFailed(packageId),
    onSettled: async () => {
      setPending(null);
      await refresh();
    },
  });

  const saveAmount = useSetPackageAmountApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdAmountPut();
  const linkLine = useLinkPackageCostLineApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsPost();
  const unlinkLine =
    useUnlinkPackageCostLineApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsItemCodeDelete();

  const data = plan.data;
  const packages: CostsByPackage[] = (data?.package_costs ?? []).map((row) => ({
    package_id: row.package_id,
    reference:
      data?.packages?.find((item) => item.id === row.package_id)?.reference ?? row.package_id,
    costs: toCosts(row, row.package_id === openPackageId ? openCosts.data?.lines : undefined),
  }));
  // El plan no trae los nodos sueltos: el código sale del enlace WBS de sus paquetes.
  const nodeLabels = new Map<string, string>();
  for (const item of data?.packages ?? []) nodeLabels.set(item.wbs.node_id, item.wbs.code);
  const nodes: CostsByNode[] = (data?.node_costs ?? []).map((row) => ({
    node_id: row.node_id,
    label: nodeLabels.get(row.node_id) ?? row.node_id,
    costs: toCosts(row),
  }));

  if (plan.isLoading) {
    return <p className="text-sm text-muted-foreground">Cargando importes…</p>;
  }
  if (plan.isError) {
    return (
      <p role="alert" className="text-sm text-destructive">
        No se pudieron leer los importes del plan. Vuelve a intentarlo.
      </p>
    );
  }

  return (
    <div className="space-y-8">
      <ProcurementCostsTable packages={packages} nodes={nodes} />
      {/* El editor va dentro del paquete que se abre: con `openPackageId` solo se pinta ese. */}
      {(openPackageId
        ? packages.filter((row) => row.package_id === openPackageId)
        : packages
      ).map((row) => (
        <PackageCostsEditor
          key={row.package_id}
          reference={row.reference}
          costs={row.costs}
          pending={pending === row.package_id}
          failed={failed === row.package_id}
          canEdit={canEdit}
          linesError={row.package_id === openPackageId && openCosts.isError}
          onSaveAmount={(amount, currency) =>
            saveAmount.mutate(
              { projectId, packageId: row.package_id, data: { amount, currency } },
              settle(row.package_id),
            )
          }
          onLinkCostLine={(itemCode, parentItemCode) =>
            linkLine.mutate(
              {
                projectId,
                packageId: row.package_id,
                data: { item_code: itemCode, parent_item_code: parentItemCode },
              },
              settle(row.package_id),
            )
          }
          onUnlinkCostLine={(itemCode) =>
            unlinkLine.mutate(
              { projectId, packageId: row.package_id, itemCode },
              settle(row.package_id),
            )
          }
        />
      ))}
    </div>
  );
}
