"use client";

import Link from "next/link";
import { useProjectDocuments } from "@/hooks/useProjectDocuments";
import { dimensionLabel } from "@/lib/dimension-labels";
import { useSelectiveRun } from "@/lib/pilot-review/use-selective-run";
import {
  deriveTripletChecklist,
  stateLabel,
  type TripletSlot,
} from "@/components/features/documents/TripletChecklist";

/**
 * The only thing Coherencia shows while the index cannot be computed (no score, no exposure value): what the
 * module does, which of the three documents are in, and the next step. The empty index tables and the matrix of
 * "DESCONOCIDO" cells stay hidden until there is data.
 */
function joinList(items: string[]): string {
  return items.length > 1
    ? `${items.slice(0, -1).join(", ")} y ${items.at(-1)}`
    : (items[0] ?? "");
}

export function nextStep(
  slots: TripletSlot[],
  selective: boolean,
  /** `score_missing_dimensions` of the dashboard summary: the backend's own list, preferred over the document list. */
  missingDimensions: readonly string[] = [],
): { text: string; uploads: string[] } {
  const missing = slots.filter((slot) => slot.state === "missing");
  // Schedule first, then budget: the order the buyer is asked for them.
  const order = ["contract", "schedule", "budget"];
  const fromDocuments = [...missing]
    .sort((a, b) => order.indexOf(a.type) - order.indexOf(b.type))
    .map((slot) => slot.label.toLowerCase());
  const fromBackend = missingDimensions
    .filter((value) => order.includes(value.trim().toLowerCase()))
    .sort(
      (a, b) =>
        order.indexOf(a.trim().toLowerCase()) -
        order.indexOf(b.trim().toLowerCase()),
    )
    .map(dimensionLabel);
  const uploads = fromBackend.length > 0 ? fromBackend : fromDocuments;
  const contract = slots.find((slot) => slot.type === "contract");
  const contractAnalyzed = contract?.state === "analyzed";
  const list = joinList(uploads.map((name) => `el ${name}`));

  if (contractAnalyzed) {
    return {
      text: `Contrato analizado; los hallazgos están en Resumen y Alertas.${
        list ? ` Para contrastarlo con el resto, sube ${list}.` : ""
      }`,
      uploads,
    };
  }
  if (uploads.length > 0) {
    const waiting = slots.some(
      (slot) => slot.state === "awaiting_approval" && !selective,
    );
    return {
      text: `Siguiente paso: sube ${list}.${waiting ? " El contrato sigue pendiente de aprobación en Revisión." : ""}`,
      uploads,
    };
  }
  if (slots.some((slot) => slot.state === "awaiting_approval")) {
    return {
      text: "Falta aprobar en Revisión los documentos pendientes para poder calcular el índice.",
      uploads,
    };
  }
  if (slots.some((slot) => slot.state === "processing")) {
    return {
      text: "Los documentos se están procesando. El índice se calculará cuando terminen.",
      uploads,
    };
  }
  return {
    text: "Los tres documentos están listos: pulsa Evaluar coherencia para calcular el índice.",
    uploads,
  };
}

export function CoherenceNotReadyCard({
  projectId,
  missingDimensions = [],
}: Readonly<{ projectId: string; missingDimensions?: readonly string[] }>) {
  const { documents, loading, error } = useProjectDocuments(projectId);
  const { selective } = useSelectiveRun(projectId);
  const { slots } = deriveTripletChecklist(documents, { selective });
  const step = nextStep(slots, selective, missingDimensions);
  // A list that did not load must not read as "everything is missing".
  const documentsKnown = !loading && !error;
  const analyzed =
    slots.find((slot) => slot.type === "contract")?.state === "analyzed";

  return (
    <section
      aria-label="Estado de la coherencia"
      data-testid="coherence-not-ready"
      className="rounded-lg border bg-card p-5 shadow-sm"
    >
      <h3 className="text-lg font-semibold">
        Todavía no hay índice de coherencia
      </h3>
      <p className="mt-1 text-sm text-muted-foreground">
        Coherencia contrasta contrato, presupuesto y cronograma entre sí.
      </p>

      {documentsKnown ? (
        <ul
          className="mt-4 grid gap-2 sm:grid-cols-3"
          aria-label="Documentos del proyecto"
        >
          {slots.map((slot) => (
            <li
              key={slot.type}
              data-testid={`coherence-doc-${slot.type}`}
              className="flex items-center justify-between rounded-md border bg-background px-3 py-2 text-sm"
            >
              <span className="font-medium">{slot.label}</span>
              <span className="text-muted-foreground">
                {stateLabel(slot.state)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      <p
        role="status"
        data-testid="coherence-next-step"
        className="mt-4 text-sm"
      >
        {step.text}
      </p>

      <div className="mt-3 flex flex-wrap gap-2">
        {step.uploads.length > 0 ? (
          <Link
            href={`/projects/${projectId}/documents`}
            className="inline-flex h-9 items-center rounded-md bg-primary px-3 text-xs font-semibold text-primary-foreground hover:bg-primary/90"
          >
            Subir {joinList(step.uploads)}
          </Link>
        ) : null}
        {analyzed ? (
          <>
            <Link
              href={`/projects/${projectId}`}
              className="inline-flex h-9 items-center rounded-md border px-3 text-xs font-medium hover:bg-muted"
            >
              Ver Resumen
            </Link>
            <Link
              href={`/projects/${projectId}/alerts`}
              className="inline-flex h-9 items-center rounded-md border px-3 text-xs font-medium hover:bg-muted"
            >
              Ver Alertas
            </Link>
          </>
        ) : null}
      </div>
    </section>
  );
}
