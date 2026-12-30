"use client";

import { useMutation } from "@tanstack/react-query";
import { useId, useState } from "react";
import type { ProcurementPackageView } from "@/lib/api/generated/models";
import { setPackageCriticalApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCriticalPut as setCritical } from "@/lib/api/generated/procurement-plan/procurement-plan";

export function ProcurementPackageCriticality({
  item,
  projectId,
  canEdit,
  refresh,
}: {
  item: Pick<ProcurementPackageView, "id" | "critical">;
  projectId: string;
  canEdit: boolean;
  refresh: () => Promise<unknown>;
}) {
  const id = useId();
  const [failed, setFailed] = useState(false);
  const mutation = useMutation({
    mutationFn: (critical: boolean) =>
      setCritical(projectId, item.id, { critical }),
    onMutate: () => setFailed(false),
    onError: () => setFailed(true),
    onSuccess: async () => {
      await refresh();
    },
  });

  return (
    <section
      aria-labelledby={`${id}-heading`}
      className="space-y-2 rounded-md border p-3 text-sm"
    >
      <h4 id={`${id}-heading`} className="font-semibold">
        Criticidad del paquete
      </h4>
      <label className="flex items-start gap-2">
        <input
          type="checkbox"
          className="mt-1"
          checked={Boolean(item.critical)}
          disabled={!canEdit || mutation.isPending}
          onChange={(event) => mutation.mutate(event.currentTarget.checked)}
        />
        <span>
          Paquete crítico
          <span className="block text-xs text-muted-foreground">
            La banda «Justo» se pinta cuando queda menos del 50 % del plazo
            acreditado; en el resto de paquetes, menos del 25 %.
          </span>
        </span>
      </label>
      {!canEdit ? (
        <p className="text-xs text-muted-foreground">
          Solo lectura: tu rol no edita el plan.
        </p>
      ) : null}
      {mutation.isPending ? (
        <p role="status" className="text-xs">
          Guardando la criticidad…
        </p>
      ) : null}
      {failed ? (
        <p role="alert" className="text-xs">
          No se pudo guardar la criticidad. Vuelve a intentarlo.
        </p>
      ) : null}
    </section>
  );
}
