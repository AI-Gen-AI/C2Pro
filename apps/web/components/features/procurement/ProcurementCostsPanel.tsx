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
  type ContractedPartOption,
  type CostLine,
  type CostsByNode,
  type CostsByPackage,
  type Money,
  type PackageCosts,
} from "./ProcurementPackageCosts";
import {
  contractedPartsQueryKey,
  linkContractedPart,
  packageContractedPartsQueryKey,
  readContractedParts,
  readPackageContractedParts,
  unlinkContractedPart,
} from "@/lib/api/services/procurement-contracted-parts";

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

function OpenPackageCosts({
  projectId,
  packageId,
  reference,
  costs,
  canEdit,
  pending,
  failed,
  contractedParts,
  contractedPartsError,
  packageContractedParts,
  onSaveAmount,
  onLinkCostLine,
  onUnlinkCostLine,
  onLinkContractedPart,
  onUnlinkContractedPart,
}: Readonly<{
  projectId: string;
  packageId: string;
  reference: string;
  costs: PackageCosts;
  canEdit: boolean;
  pending: boolean;
  failed: boolean;
  contractedParts: ContractedPartOption[] | null;
  contractedPartsError: boolean;
  onSaveAmount: (amount: Money | null, currency: string) => void;
  onLinkCostLine: (itemCode: string, parentItemCode: string | null) => void;
  onUnlinkCostLine: (itemCode: string) => void;
  packageContractedParts: string[] | null;
  onLinkContractedPart: (itemCode: string) => void;
  onUnlinkContractedPart: (itemCode: string) => void;
}>) {
  // Cada paquete abierto pide sus líneas por su cuenta: el plan no las trae y una consulta
  // dentro de un map rompería las reglas de hooks.
  const lines = useQuery(
    getReadPackageCostsApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsGetQueryOptions(
      projectId,
      packageId,
      { query: { enabled: Boolean(projectId && packageId) } },
    ),
  );
  // Las partidas del paquete abierto, por su ruta: es lo que dice qué cuelga ya de él.
  const parts = useQuery({
    queryKey: packageContractedPartsQueryKey(projectId, packageId),
    queryFn: ({ signal }) => readPackageContractedParts(projectId, packageId, signal),
    enabled: Boolean(projectId && packageId),
  });
  return (
    <PackageCostsEditor
      reference={reference}
      packageContractedParts={
        packageContractedParts ??
        (Array.isArray(parts.data) ? parts.data.map((part) => part.item_code) : null)
      }
      onLinkContractedPart={onLinkContractedPart}
      onUnlinkContractedPart={onUnlinkContractedPart}
      costs={{
        ...costs,
        lines: lines.data?.lines?.map(
          (line): CostLine => ({
            item_code: line.item_code,
            parent_item_code: line.parent_item_code ?? null,
            amount: line.amount,
            currency: line.currency ?? null,
          }),
        ),
      }}
      pending={pending}
      failed={failed}
      canEdit={canEdit}
      linesError={lines.isError}
      contractedParts={contractedParts}
      contractedPartsError={contractedPartsError}
      onSaveAmount={onSaveAmount}
      onLinkCostLine={onLinkCostLine}
      onUnlinkCostLine={onUnlinkCostLine}
    />
  );
}


export function ProcurementCostsPanel({
  projectId,
  openPackageIds = [],
  canEdit = true,
}: Readonly<{ projectId: string; openPackageIds?: string[]; canEdit?: boolean }>) {
  const queryClient = useQueryClient();
  const plan = useReadProcurementPlanApiV1ProjectsProjectIdProcurementPlanGet(projectId, {
    query: { enabled: Boolean(projectId) },
  });
  const [pending, setPending] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);

  // Las partidas contratadas se piden una vez por proyecto: las comparten todos los paquetes
  // abiertos, y son la lista de la que cuelga cada línea de coste.
  const contractedParts = useQuery({
    queryKey: contractedPartsQueryKey(projectId),
    queryFn: ({ signal }) => readContractedParts(projectId, signal),
    enabled: Boolean(projectId) && canEdit,
  });

  const refresh = async () => {
    await queryClient.invalidateQueries({
      queryKey: getReadProcurementPlanApiV1ProjectsProjectIdProcurementPlanGetQueryKey(projectId),
    });
    for (const packageId of openPackageIds) {
      await queryClient.invalidateQueries({
        queryKey:
          getReadPackageCostsApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsGetQueryKey(
            projectId,
            packageId,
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
    costs: toCosts(row),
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
      {/* Sólo se pinta editor de los paquetes abiertos: sin ninguno abierto, ninguno. */}
      {openPackageIds
        .map((id) => packages.find((row) => row.package_id === id))
        .filter((row): row is CostsByPackage => Boolean(row))
        .map((row) => (
          <OpenPackageCosts
            key={row.package_id}
            projectId={projectId}
            packageId={row.package_id}
            reference={row.reference}
            costs={row.costs}
            canEdit={canEdit}
            pending={pending === row.package_id}
            failed={failed === row.package_id}
            contractedParts={contractedParts.data ?? null}
            contractedPartsError={contractedParts.isError}
            packageContractedParts={null}
            onLinkContractedPart={(itemCode) => {
              // Se enlaza por su ruta y se refresca el paquete: el selector lee de ahí.
              setPending(row.package_id);
              setFailed(null);
              void linkContractedPart(projectId, row.package_id, itemCode)
                .catch(() => setFailed(row.package_id))
                .finally(async () => {
                  setPending(null);
                  await queryClient.invalidateQueries({
                    queryKey: packageContractedPartsQueryKey(projectId, row.package_id),
                  });
                  await refresh();
                });
            }}
            onUnlinkContractedPart={(itemCode) => {
              setPending(row.package_id);
              setFailed(null);
              void unlinkContractedPart(projectId, row.package_id, itemCode)
                .catch(() => setFailed(row.package_id))
                .finally(async () => {
                  setPending(null);
                  await queryClient.invalidateQueries({
                    queryKey: packageContractedPartsQueryKey(projectId, row.package_id),
                  });
                  await refresh();
                });
            }}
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
