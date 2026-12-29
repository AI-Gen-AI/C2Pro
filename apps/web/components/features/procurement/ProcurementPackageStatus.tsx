"use client";

import { useMutation } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import type {
  PackageStatus,
  ProcurementPackageView,
} from "@/lib/api/generated/models";
import { recordProcurementPackageStatusApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdStatusEventsPost as recordStatus } from "@/lib/api/generated/procurement-plan/procurement-plan";

export const PROCUREMENT_STATUS_LABELS: Record<PackageStatus, string> = {
  pending_offers: "Pendiente de pedir ofertas",
  in_offers: "En ofertas",
  awarded: "Adjudicado",
  order_issued: "Pedido emitido",
  in_fabrication: "En fabricación",
  in_transit: "En tránsito",
  received_on_site: "Recibido en obra",
};
const OPTIONS = Object.entries(PROCUREMENT_STATUS_LABELS) as [
  PackageStatus,
  string,
][];
const DATE = new Intl.DateTimeFormat("es-ES", {
  dateStyle: "medium",
  timeZone: "UTC",
});

function parseEffectiveDate(value: string): string | null {
  const parts = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(value.trim());
  if (!parts) return null;
  const [, day, month, year] = parts;
  const iso = `${year}-${month}-${day}`;
  const date = new Date(`${iso}T00:00:00Z`);
  return Number(year) > 0 &&
    !Number.isNaN(date.getTime()) &&
    date.toISOString().slice(0, 10) === iso
    ? iso
    : null;
}

export function ProcurementPackageStatus({
  item,
  asOf,
  projectId,
  canEdit,
  refresh,
}: {
  item: Pick<
    ProcurementPackageView,
    "id" | "current_status" | "status_history"
  >;
  asOf: string;
  projectId: string;
  canEdit: boolean;
  refresh: () => Promise<unknown>;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [stage, setStage] = useState<PackageStatus | "">("");
  const [date, setDate] = useState("");
  const [saved, setSaved] = useState(false);
  const effectiveDate = parseEffectiveDate(date);
  const mutation = useMutation({
    mutationFn: () => {
      if (!stage || !effectiveDate || effectiveDate > asOf)
        throw new Error("A recorded status requires a valid effective date");
      return recordStatus(projectId, item.id, {
        status: stage,
        effective_on: effectiveDate,
      });
    },
    onSuccess: async () => {
      setOpen(false);
      setStage("");
      setDate("");
      setSaved(true);
      await refresh();
    },
  });

  return (
    <section
      aria-labelledby={`${id}-heading`}
      className="space-y-2 rounded-md border p-3 text-sm"
    >
      <h4 id={`${id}-heading`} className="font-semibold">
        Estado de compra
      </h4>
      {item.current_status ? (
        <p className="break-words">
          {PROCUREMENT_STATUS_LABELS[item.current_status.status]} ·{" "}
          <time dateTime={item.current_status.effective_on}>
            {DATE.format(new Date(item.current_status.effective_on))}
          </time>
        </p>
      ) : (
        <p className="text-muted-foreground">Sin estado registrado</p>
      )}
      {item.status_history.length ? (
        <details>
          <summary className="cursor-pointer font-medium">
            Historial de estados ({item.status_history.length})
          </summary>
          <ol className="mt-1 divide-y">
            {item.status_history.map((event) => (
              <li
                key={event.id}
                className="flex flex-wrap justify-between gap-x-3 py-2"
              >
                <span>{PROCUREMENT_STATUS_LABELS[event.status]}</span>
                <time
                  dateTime={event.effective_on}
                  className="text-muted-foreground"
                >
                  {DATE.format(new Date(event.effective_on))}
                </time>
              </li>
            ))}
          </ol>
        </details>
      ) : null}
      {saved ? <p role="status">Estado registrado.</p> : null}
      {canEdit && !open ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            mutation.reset();
            setSaved(false);
            setOpen(true);
          }}
        >
          Registrar estado
        </Button>
      ) : null}
      {canEdit && open ? (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (
              !mutation.isPending &&
              stage &&
              effectiveDate &&
              effectiveDate <= asOf
            )
              mutation.mutate();
          }}
        >
          <label htmlFor={`${id}-stage`} className="block">
            Estado registrado
          </label>
          <select
            id={`${id}-stage`}
            className="min-h-10 w-full rounded-md border bg-background px-2"
            required
            value={stage}
            onChange={(event) =>
              setStage(event.currentTarget.value as PackageStatus | "")
            }
          >
            <option value="">Selecciona un estado</option>
            {OPTIONS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <label htmlFor={`${id}-date`} className="block">
            Fecha efectiva
          </label>
          <input
            id={`${id}-date`}
            type="text"
            placeholder="dd/mm/aaaa"
            maxLength={10}
            aria-describedby={`${id}-date-format`}
            className="min-h-10 w-full rounded-md border bg-background px-2"
            required
            value={date}
            onChange={(event) => setDate(event.currentTarget.value)}
          />
          <p id={`${id}-date-format`} className="text-xs text-muted-foreground">
            {date && (!effectiveDate || effectiveDate > asOf)
              ? "Introduce una fecha válida que no sea futura (dd/mm/aaaa)."
              : "Formato: dd/mm/aaaa."}
          </p>
          {mutation.isError ? (
            <p role="alert">
              No se pudo registrar el estado. Tus datos se conservan.
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <Button
              type="submit"
              size="sm"
              disabled={
                mutation.isPending ||
                !stage ||
                !effectiveDate ||
                effectiveDate > asOf
              }
            >
              {mutation.isPending ? "Guardando…" : "Guardar estado"}
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={mutation.isPending}
              onClick={() => {
                setOpen(false);
                setStage("");
                setDate("");
              }}
            >
              Cancelar
            </Button>
          </div>
        </form>
      ) : null}
    </section>
  );
}
