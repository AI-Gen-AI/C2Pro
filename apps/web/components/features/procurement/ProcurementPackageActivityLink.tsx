"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import type { ProcurementPackageView } from "@/lib/api/generated/models";
import {
  approveStructuredWbsLinkApiV1ProjectsProjectIdStructuredWbsCanonicalLinksPost as approveLink,
  listApprovedScheduleActivitiesApiV1ProjectsProjectIdStructuredWbsScheduleActivitiesGet as listActivities,
} from "@/lib/api/generated/structured-wbs-links/structured-wbs-links";

/**
 * Elegir la actividad del cronograma aprobado que fija la fecha de este paquete.
 *
 * No confirma nada: enlaza el nodo del paquete con una fila del cronograma aprobado, y la fecha
 * en obra la sigue resolviendo el servidor desde ese vínculo. Si no hay línea base aprobada, se
 * dice tal cual y no se ofrece un selector vacío.
 */
export function ProcurementPackageActivityLink({
  item,
  projectId,
  canEdit,
  refresh,
}: {
  item: Pick<ProcurementPackageView, "id" | "wbs">;
  projectId: string;
  canEdit: boolean;
  refresh: () => Promise<unknown>;
}) {
  const id = useId();
  const [selected, setSelected] = useState("");
  const [failed, setFailed] = useState(false);
  const activities = useQuery({
    queryKey: ["schedule-activities", projectId, item.wbs.node_id],
    queryFn: ({ signal }) => listActivities(projectId, signal),
    enabled: canEdit,
  });
  const mutation = useMutation({
    mutationFn: (activity: string) =>
      approveLink(projectId, {
        family: "schedule",
        source_document_id: String(activities.data?.document_id ?? ""),
        source_revision_id: String(activities.data?.revision_id ?? ""),
        expected_blob_hash: String(activities.data?.blob_hash ?? ""),
        source_locator: activity,
        expected_wbs_baseline_id: item.wbs.baseline_id,
        expected_wbs_node_id: item.wbs.node_id,
        approval: "APPROVE_CANONICAL_LINK",
        idempotency_key: `paquete-${item.id}-${activity}`.slice(0, 128),
        reason: "El paquete se fija con esta actividad del cronograma aprobado",
      }),
    onMutate: () => setFailed(false),
    onError: () => setFailed(true),
    onSuccess: async () => {
      await refresh();
    },
  });

  const options = activities.data?.activities ?? [];

  return (
    <section
      aria-labelledby={`${id}-heading`}
      className="space-y-2 rounded-md border p-3 text-sm"
    >
      <h4 id={`${id}-heading`} className="font-semibold">
        Actividad del cronograma
      </h4>
      {!canEdit ? (
        <p className="text-xs text-muted-foreground">
          Solo lectura: tu rol no edita el plan.
        </p>
      ) : activities.isLoading ? (
        <p className="text-xs text-muted-foreground">
          Leyendo el cronograma aprobado…
        </p>
      ) : activities.isError ? (
        <p className="text-xs text-destructive">
          No se pudo leer el cronograma aprobado del proyecto.
        </p>
      ) : options.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          Todavía no hay un cronograma aprobado como línea base en este
          proyecto, así que no hay actividades que enlazar.
        </p>
      ) : (
        <>
          <label className="block space-y-1">
            <span className="text-xs text-muted-foreground">
              Actividad que fija la fecha en obra
            </span>
            <select
              className="w-full rounded border p-1"
              value={selected}
              disabled={mutation.isPending}
              onChange={(event) => setSelected(event.currentTarget.value)}
            >
              <option value="">Elige una actividad</option>
              {options.map((activity) => (
                <option key={activity.row_locator} value={activity.row_locator}>
                  {activity.activity} · {activity.needed_on_site}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="rounded bg-primary px-3 py-1 text-primary-foreground disabled:opacity-50"
            disabled={!selected || mutation.isPending}
            onClick={() => mutation.mutate(selected)}
          >
            Enlazar actividad
          </button>
        </>
      )}
      {mutation.isPending ? (
        <p className="text-xs text-muted-foreground">Enlazando…</p>
      ) : null}
      {failed ? (
        <p className="text-xs text-destructive">
          No se pudo enlazar: el cronograma o la WBS han cambiado. Vuelve a leer
          el proyecto e inténtalo otra vez.
        </p>
      ) : null}
    </section>
  );
}
