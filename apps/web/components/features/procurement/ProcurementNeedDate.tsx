"use client";

import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  listNeedActivitiesApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdNeedActivitiesGet as listActivities,
  previewNeedDateApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdNeedDatePreviewGet as previewDate,
} from "@/lib/api/generated/procurement-plan/procurement-plan";

export function ProcurementNeedDate({
  projectId,
  packageId,
  cacheScope,
}: {
  projectId: string;
  packageId: string;
  cacheScope: string;
}) {
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState("");
  const [submitted, setSubmitted] = useState("");
  const id = useId();
  const activities = useQuery({
    queryKey: ["procurement-need-activities", cacheScope, projectId, packageId],
    enabled: open,
    queryFn: ({ signal }) => listActivities(projectId, packageId, signal),
    gcTime: 0,
    retry: false,
  });
  const preview = useQuery({
    queryKey: [
      "procurement-need-date",
      cacheScope,
      projectId,
      packageId,
      submitted,
    ],
    enabled: open && Boolean(submitted),
    queryFn: ({ signal }) =>
      previewDate(projectId, packageId, { link_event_id: submitted }, signal),
    gcTime: 0,
    retry: false,
  });
  const options = activities.data?.activities ?? [];
  const labels = options.map(
    (item) => item.activity_name?.trim() || "Actividad sin nombre",
  );
  const repeatedNames = new Set(
    labels.filter((name, index) => labels.indexOf(name) !== index),
  );
  const selectedActivity = options.find(
    (item) => item.link_event_id === selected,
  );
  const previewResult = preview.data;
  const date = previewResult?.needed_on_site;
  const formatted = date
    ? new Intl.DateTimeFormat("es-ES", {
        dateStyle: "medium",
        timeZone: "UTC",
      }).format(new Date(`${date}T00:00:00Z`))
    : null;

  return (
    <section
      className="space-y-2 rounded-md border p-3 text-sm"
      aria-label="Fecha necesaria en obra"
    >
      <Button
        type="button"
        variant="outline"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => {
          setSelected("");
          setSubmitted("");
          setOpen(!open);
        }}
      >
        {open ? "Ocultar consulta" : "Consultar fecha necesaria en obra"}
      </Button>
      <div id={id} hidden={!open} className="space-y-2">
        <p>
          Vista previa del cronograma aprobado. La actividad elegida no se
          guarda.
        </p>
        {open && activities.isPending ? (
          <p role="status">Cargando actividades enlazadas…</p>
        ) : null}
        {activities.isError ? (
          <p role="alert">
            No se pudieron consultar las actividades.{" "}
            <Button
              type="button"
              variant="link"
              onClick={() => void activities.refetch()}
            >
              Reintentar
            </Button>
          </p>
        ) : null}
        {activities.isSuccess && !options.length ? (
          <p>
            No se encontraron actividades vigentes con fecha de inicio enlazadas
            a este nodo.
          </p>
        ) : null}
        {activities.data?.list_may_be_incomplete ? (
          <p>
            Se muestran hasta 20 enlaces recientes. Puede haber otros en la WBS.
          </p>
        ) : null}
        {options.length ? (
          <form
            className="space-y-2"
            onSubmit={(event) => {
              event.preventDefault();
              if (selected === submitted) void preview.refetch();
              else setSubmitted(selected);
            }}
          >
            <label className="block font-medium" htmlFor={`${id}-activity`}>
              Actividad enlazada
            </label>
            <select
              id={`${id}-activity`}
              className="block max-w-full rounded-md border bg-background p-2"
              aria-describedby={selectedActivity ? `${id}-evidence` : undefined}
              value={selected}
              onChange={(event) => {
                setSelected(event.target.value);
                setSubmitted("");
              }}
            >
              <option value="">Selecciona una actividad</option>
              {options.map((item, index) => (
                <option key={item.link_event_id} value={item.link_event_id}>
                  {labels[index]}
                  {repeatedNames.has(labels[index])
                    ? ` (${[item.activity, item.row_locator].filter(Boolean).join(" · ")})`
                    : ""}
                </option>
              ))}
            </select>
            {selectedActivity ? (
              <p
                id={`${id}-evidence`}
                className="break-words text-xs text-muted-foreground"
              >
                Fila de origen: {selectedActivity.row_locator}
                {selectedActivity.activity
                  ? ` · ${selectedActivity.activity}`
                  : ""}
                .
              </p>
            ) : null}
            <Button
              type="submit"
              variant="secondary"
              disabled={!selected || Boolean(submitted && preview.isFetching)}
            >
              Comprobar fecha
            </Button>
          </form>
        ) : null}
        {submitted && preview.isFetching ? (
          <p role="status">Verificando la fuente aprobada…</p>
        ) : null}
        {submitted && !preview.isFetching && preview.isError ? (
          <p role="alert">No se pudo comprobar la fecha desde el cronograma.</p>
        ) : null}
        {submitted && !preview.isFetching && preview.isSuccess ? (
          formatted ? (
            <div role="status" className="space-y-1">
              <p>
                <strong>Fecha necesaria en obra:</strong>{" "}
                <time dateTime={date ?? undefined}>{formatted}</time>
              </p>
              <p className="break-words text-muted-foreground">
                Cronograma aprobado: {previewResult?.activity} ·{" "}
                {previewResult?.row_locator}.
              </p>
            </div>
          ) : (
            <p role="status">
              Fecha no disponible: no se pudo verificar el inicio de esta
              actividad en el cronograma aprobado vigente.
            </p>
          )
        ) : null}
      </div>
    </section>
  );
}
