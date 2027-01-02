"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import type {
  PackageTimingStep,
  PackageTimingStepStage,
  ProcurementTimingOrigin,
} from "@/lib/api/generated/models";
import {
  confirmPackageTimingApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdTimingConfirmPost as confirmTiming,
  listNeedActivitiesApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdNeedActivitiesGet as listActivities,
  readPackageTimingApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdTimingGet as readTiming,
  savePackageTimingApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdTimingPut as saveTiming,
} from "@/lib/api/generated/procurement-plan/procurement-plan";

const STAGES: { stage: PackageTimingStepStage; label: string }[] = [
  { stage: "fabrication", label: "Fabricación" },
  { stage: "transport", label: "Transporte" },
  { stage: "inspection_or_fat", label: "Inspección o FAT" },
  { stage: "customs", label: "Aduana" },
];

const ORIGINS: { value: ProcurementTimingOrigin; label: string }[] = [
  { value: "approved_source", label: "Aprobado por la fuente" },
  { value: "user_confirmed", label: "Confirmado por el equipo" },
  { value: "supplier_confirmed", label: "Confirmado por el proveedor" },
  { value: "c2pro_estimate", label: "Estimado por C2Pro" },
];

type DraftStep = {
  days: string;
  origin: ProcurementTimingOrigin;
  reference: string;
  // null es «no lo hemos preguntado todavía»: no se firma un orden que nadie ha dicho.
  predecessors: PackageTimingStepStage[] | null;
};

type Draft = Record<PackageTimingStepStage, DraftStep>;

const EMPTY: DraftStep = {
  days: "0",
  origin: "c2pro_estimate",
  reference: "",
  predecessors: null,
};

function emptyDraft(): Draft {
  return {
    fabrication: { ...EMPTY },
    transport: { ...EMPTY },
    inspection_or_fat: { ...EMPTY },
    customs: { ...EMPTY },
  };
}

function draftFrom(steps: PackageTimingStep[]): Draft {
  const draft = emptyDraft();
  for (const step of steps) {
    draft[step.stage] = {
      days: String(step.calendar_days),
      origin: step.evidence_origin,
      reference: step.evidence_ref,
      predecessors: step.predecessors ?? null,
    };
  }
  return draft;
}

function statusOf(error: unknown): number | undefined {
  if (typeof error !== "object" || error === null || !("response" in error)) {
    return undefined;
  }
  return (error as { response?: { status?: number } }).response?.status;
}

function formatDate(value: string | null | undefined) {
  if (!value) return null;
  return new Intl.DateTimeFormat("es-ES", {
    dateStyle: "medium",
    timeZone: "UTC",
  }).format(new Date(`${value}T00:00:00Z`));
}

export function ProcurementPackageTiming({
  projectId,
  packageId,
  cacheScope,
  canEdit,
  refresh,
}: {
  projectId: string;
  packageId: string;
  cacheScope: string;
  canEdit: boolean;
  refresh: () => Promise<unknown>;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<Draft>(emptyDraft);
  const [linkEventId, setLinkEventId] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);

  const timing = useQuery({
    queryKey: ["procurement-timing", cacheScope, projectId, packageId],
    enabled: open,
    queryFn: ({ signal }) => readTiming(projectId, packageId, signal),
    gcTime: 0,
    retry: false,
  });
  const activities = useQuery({
    queryKey: ["procurement-need-activities", cacheScope, projectId, packageId],
    enabled: open,
    queryFn: ({ signal }) => listActivities(projectId, packageId, signal),
    gcTime: 0,
    retry: false,
  });

  const version = timing.data?.version;
  useEffect(() => {
    if (version === undefined) return;
    setDraft(draftFrom(timing.data?.steps ?? []));
    setLinkEventId(timing.data?.link_event_id ?? "");
    setDirty(false);
  }, [version, timing.data]);

  const save = useMutation({
    mutationFn: (steps: PackageTimingStep[]) =>
      saveTiming(projectId, packageId, {
        expected_version: version ?? 0,
        link_event_id: linkEventId,
        steps,
      }),
    onMutate: () => setMessage(null),
    onError: (error) => {
      setMessage(
        statusOf(error) === 409
          ? "Otra persona cambió el plazo mientras editabas. Vuelve a abrir el detalle para ver la versión buena antes de guardar."
          : statusOf(error) === 422
            ? "El cronograma aprobado ya no respalda esa actividad, así que no se ha guardado nada. Elige otra actividad o vuelve a aprobar el cronograma."
            : "No se pudo guardar el plazo. Vuelve a intentarlo.",
      );
    },
    onSuccess: async () => {
      setDirty(false);
      setMessage("Plazo guardado, sin confirmar.");
      await refresh();
      await timing.refetch();
    },
  });

  const confirm = useMutation({
    mutationFn: () =>
      confirmTiming(projectId, packageId, { expected_version: version ?? 0 }),
    onMutate: () => setMessage(null),
    onError: (error) => {
      setMessage(
        statusOf(error) === 409
          ? "La versión del plazo cambió: no se ha confirmado nada. Vuelve a abrir el detalle."
          : statusOf(error) === 422
            ? "La actividad aprobada ya no coincide con la guardada. Vuelve a guardar el plazo antes de confirmarlo."
            : "No se pudo confirmar el plazo. Vuelve a intentarlo.",
      );
    },
    onSuccess: async () => {
      setMessage("Plazo confirmado. Ya cuenta para «comprar antes de».");
      await refresh();
      await timing.refetch();
    },
  });

  const options = activities.data?.activities ?? [];
  const steps: PackageTimingStep[] = STAGES.map(({ stage }) => ({
    stage,
    calendar_days: Number.parseInt(draft[stage].days || "0", 10) || 0,
    evidence_origin: draft[stage].origin,
    evidence_ref: draft[stage].reference.trim(),
    predecessors: draft[stage].predecessors,
  }));
  const missingReference = steps.find((step) => !step.evidence_ref);
  const missingOrder = steps.some((step) => step.predecessors === null);
  const busy = save.isPending || confirm.isPending;

  function update(stage: PackageTimingStepStage, patch: Partial<DraftStep>) {
    setDirty(true);
    setDraft((current) => ({ ...current, [stage]: { ...current[stage], ...patch } }));
  }

  function orderValue(step: DraftStep): string {
    if (step.predecessors === null) return "sin-responder";
    return step.predecessors.length ? step.predecessors[0] : "adjudicacion";
  }

  function setOrder(stage: PackageTimingStepStage, value: string) {
    update(stage, {
      predecessors:
        value === "sin-responder" ? null : value === "adjudicacion" ? [] : [value as PackageTimingStepStage],
    });
  }

  const onSite = formatDate(timing.data?.required_on_site);
  const confirmedAt = timing.data?.confirmed_at
    ? new Intl.DateTimeFormat("es-ES", { dateStyle: "medium", timeStyle: "short" }).format(
        new Date(timing.data.confirmed_at),
      )
    : null;

  return (
    <section
      className="space-y-2 rounded-md border p-3 text-sm"
      aria-label="Plazo del paquete"
    >
      <Button
        type="button"
        variant="outline"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => {
          setMessage(null);
          setOpen(!open);
        }}
      >
        {open ? "Ocultar el plazo" : "Plazo del paquete: fechas, etapas y confirmación"}
      </Button>
      <div id={id} hidden={!open} className="space-y-3">
        {open && timing.isPending ? (
          <p role="status">Cargando el plazo guardado…</p>
        ) : null}
        {timing.isError ? (
          <p role="alert">
            No se pudo leer el plazo del paquete.{" "}
            <Button type="button" variant="link" onClick={() => void timing.refetch()}>
              Reintentar
            </Button>
          </p>
        ) : null}
        {timing.isSuccess ? (
          <p role="status" className="text-xs text-muted-foreground">
            {onSite ? `Fecha necesaria en obra: ${onSite}. ` : "Sin fecha confirmada. "}
            {timing.data.confirmed
              ? `Confirmado${confirmedAt ? ` el ${confirmedAt}` : ""}.`
              : "Sin confirmar."}{" "}
            Versión {timing.data.version}.
          </p>
        ) : null}
        {!canEdit ? (
          <p className="text-xs text-muted-foreground">
            Solo lectura: tu rol no edita el plan.
          </p>
        ) : null}

        {canEdit && timing.isSuccess ? (
          <form
            className="space-y-3"
            onSubmit={(event) => {
              event.preventDefault();
              if (!linkEventId || missingReference || missingOrder) return;
              save.mutate(steps);
            }}
          >
            <div>
              <label className="block font-medium" htmlFor={`${id}-activity`}>
                Actividad aprobada que fija la fecha
              </label>
              <select
                id={`${id}-activity`}
                className="block max-w-full rounded-md border bg-background p-2"
                value={linkEventId}
                disabled={busy}
                onChange={(event) => {
                  setDirty(true);
                  setLinkEventId(event.target.value);
                }}
              >
                <option value="">Selecciona una actividad del cronograma</option>
                {options.map((item) => (
                  <option key={item.link_event_id} value={item.link_event_id}>
                    {item.activity_name?.trim() || "Actividad sin nombre"}
                    {` · ${item.row_locator}`}
                  </option>
                ))}
              </select>
              <p className="text-xs text-muted-foreground">
                La fecha no se teclea: la resuelve el servidor desde el cronograma aprobado.
              </p>
            </div>

            <table className="w-full text-left text-xs">
              <caption className="pb-1 text-left font-medium">Etapas del recorrido</caption>
              <thead>
                <tr>
                  <th scope="col">Etapa</th>
                  <th scope="col">Días</th>
                  <th scope="col">Depende de</th>
                  <th scope="col">Evidencia</th>
                  <th scope="col">Referencia</th>
                </tr>
              </thead>
              <tbody>
                {STAGES.map(({ stage, label }) => (
                  <tr key={stage} className="align-top">
                    <th scope="row" className="py-1 pr-2 font-medium">
                      {label}
                    </th>
                    <td className="py-1 pr-2">
                      <input
                        type="number"
                        min={0}
                        className="w-16 rounded-md border bg-background p-1"
                        aria-label={`Días de ${label}`}
                        value={draft[stage].days}
                        disabled={busy}
                        onChange={(event) => update(stage, { days: event.target.value })}
                      />
                    </td>
                    <td className="py-1 pr-2">
                      <select
                        className="rounded-md border bg-background p-1"
                        aria-label={`Depende de ${label}`}
                        value={orderValue(draft[stage])}
                        disabled={busy}
                        onChange={(event) => setOrder(stage, event.target.value)}
                      >
                        <option value="sin-responder">Sin responder</option>
                        <option value="adjudicacion">Arranca en la adjudicación</option>
                        {STAGES.filter((other) => other.stage !== stage).map((other) => (
                          <option key={other.stage} value={other.stage}>
                            Después de {other.label.toLowerCase()}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="py-1 pr-2">
                      <select
                        className="rounded-md border bg-background p-1"
                        aria-label={`Evidencia de ${label}`}
                        value={draft[stage].origin}
                        disabled={busy}
                        onChange={(event) =>
                          update(stage, { origin: event.target.value as ProcurementTimingOrigin })
                        }
                      >
                        {ORIGINS.map((origin) => (
                          <option key={origin.value} value={origin.value}>
                            {origin.label}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="py-1">
                      <input
                        type="text"
                        maxLength={255}
                        className="w-full rounded-md border bg-background p-1"
                        aria-label={`Referencia de ${label}`}
                        placeholder="Documento y página, o «No aplica»"
                        value={draft[stage].reference}
                        disabled={busy}
                        onChange={(event) => update(stage, { reference: event.target.value })}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>

            <div className="flex flex-wrap gap-2">
              <Button
                type="submit"
                disabled={busy || !linkEventId || Boolean(missingReference) || missingOrder}
              >
                Guardar el plazo
              </Button>
              <Button
                type="button"
                variant="secondary"
                disabled={busy || timing.data.confirmed || timing.data.version === 0 || dirty}
                onClick={() => confirm.mutate()}
              >
                Confirmar el plazo
              </Button>
            </div>
            {!linkEventId ? (
              <p className="text-xs text-muted-foreground">
                Elige la actividad aprobada para poder guardar.
              </p>
            ) : null}
            {missingReference ? (
              <p className="text-xs text-muted-foreground">
                Cada etapa necesita su referencia; escribe «No aplica» si no la tiene.
              </p>
            ) : null}
            {missingOrder ? (
              <p className="text-xs text-muted-foreground">
                Dinos de qué depende cada etapa. Si arranca en la adjudicación, elígela;
                mientras no lo digas, el plazo no se puede calcular bien.
              </p>
            ) : null}
            {dirty && !missingReference && !missingOrder ? (
              <p className="text-xs text-muted-foreground">
                Hay cambios sin guardar: guarda antes de confirmar.
              </p>
            ) : null}
          </form>
        ) : null}
        {busy ? (
          <p role="status" className="text-xs">
            Guardando el plazo…
          </p>
        ) : null}
        {message ? (
          <p role="status" className="text-xs">
            {message}
          </p>
        ) : null}
      </div>
    </section>
  );
}
