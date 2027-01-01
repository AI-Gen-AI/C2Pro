"use client";

import Link from "next/link";
import { useProjectDocuments } from "@/hooks/useProjectDocuments";
import { dimensionLabel } from "@/lib/dimension-labels";
import { selectiveStatusLabel } from "@/lib/pilot-review/selective-status";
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

export type DocumentsStatus = "loading" | "error" | "ready";

/** The order the buyer is asked for the documents. */
const ORDER = ["contract", "budget", "schedule"];

export function nextStep(
  slots: TripletSlot[],
  selective: boolean,
  /** `score_missing_dimensions` of the dashboard summary: the backend's own list, preferred over the document list. */
  missingDimensions: readonly string[] = [],
  documentsStatus: DocumentsStatus = "ready",
): { text: string; uploads: string[] } {
  const fromBackend = missingDimensions
    .filter((value) => ORDER.includes(value.trim().toLowerCase()))
    .sort((a, b) => ORDER.indexOf(a.trim().toLowerCase()) - ORDER.indexOf(b.trim().toLowerCase()))
    .map(dimensionLabel);
  const known = documentsStatus === "ready";
  // A list that is loading or failed says nothing about what is missing: never "no subido" from it.
  const fromDocuments = known
    ? slots
        .filter((slot) => slot.state === "missing")
        .sort((a, b) => ORDER.indexOf(a.type) - ORDER.indexOf(b.type))
        .map((slot) => slot.label.toLowerCase())
    : [];
  const uploads = fromBackend.length > 0 ? fromBackend : fromDocuments;
  const list = joinList(uploads.map((name) => `el ${name}`));
  const analyzed = slots.find((slot) => slot.type === "contract")?.state === "analyzed";
  const processing = known
    ? slots.filter((slot) => slot.state === "processing")
    : [];
  const awaiting = known && !selective && slots.some((slot) => slot.state === "awaiting_approval");

  const parts: string[] = [];
  if (analyzed) parts.push("El análisis del contrato ha terminado. Consulta los hallazgos en Resumen y Alertas.");
  if (!known && uploads.length === 0) {
    parts.push(
      documentsStatus === "loading"
        ? "Comprobando los documentos del proyecto…"
        : "No se ha podido cargar la lista de documentos. Recarga la página para ver qué falta.",
    );
    return { text: parts.join(" "), uploads };
  }
  if (uploads.length > 0) {
    parts.push(analyzed ? `Para comparar los tres documentos, sube ${list}.` : `Siguiente paso: sube ${list}.`);
  }
  if (processing.length > 0) {
    parts.push("Estamos preparando los documentos. Cuando estén listos, podrás evaluar la coherencia.");
  }
  if (awaiting) parts.push("El contrato sigue pendiente de aprobación en Revisión.");
  if (uploads.length === 0 && processing.length === 0 && !awaiting) {
    parts.push(
      "Los tres documentos están disponibles. Pulsa Evaluar coherencia para comprobar si hay datos suficientes.",
    );
  }
  return { text: parts.join(" "), uploads };
}

export function CoherenceNotReadyCard({
  projectId,
  missingDimensions = [],
}: Readonly<{ projectId: string; missingDimensions?: readonly string[] }>) {
  const { documents, loading, error } = useProjectDocuments(projectId);
  const { selective, pendingDecisions } = useSelectiveRun(projectId);
  const { slots } = deriveTripletChecklist(documents, { selective });
  const documentsStatus: DocumentsStatus = error ? "error" : loading ? "loading" : "ready";
  const step = nextStep(slots, selective, missingDimensions, documentsStatus);
  const analyzed = slots.find((slot) => slot.type === "contract")?.state === "analyzed";

  return (
    <section
      aria-label="Estado de la coherencia"
      data-testid="coherence-not-ready"
      className="rounded-lg border bg-card p-5 shadow-sm"
    >
      <h3 className="text-lg font-semibold">Índice de coherencia no disponible</h3>
      <p className="mt-1 text-sm text-muted-foreground">
        Compara el contrato, el presupuesto y el cronograma para detectar posibles discrepancias de alcance, costes y plazos.
      </p>

      {documentsStatus === "ready" ? (
        <ul className="mt-4 grid gap-2 sm:grid-cols-3" aria-label="Documentos del proyecto">
          {slots.map((slot) => (
            <li
              key={slot.type}
              data-testid={`coherence-doc-${slot.type}`}
              className="flex items-center justify-between gap-2 rounded-md border bg-background px-3 py-2 text-sm"
            >
              <span className="font-medium">{slot.label}</span>
              <span className="text-right text-muted-foreground">
                {slot.state === "analyzed" ? selectiveStatusLabel(pendingDecisions) : stateLabel(slot.state)}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p
          role={documentsStatus === "error" ? "alert" : "status"}
          data-testid="coherence-documents-state"
          className="mt-4 text-sm text-muted-foreground"
        >
          {documentsStatus === "loading"
            ? "Cargando los documentos del proyecto…"
            : "No se pudo cargar la lista de documentos del proyecto."}
        </p>
      )}

      <p role="status" data-testid="coherence-next-step" className="mt-4 text-sm">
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
            <Link href={`/projects/${projectId}`} className="inline-flex h-9 items-center rounded-md border px-3 text-xs font-medium hover:bg-muted">
              Ver Resumen
            </Link>
            <Link href={`/projects/${projectId}/alerts`} className="inline-flex h-9 items-center rounded-md border px-3 text-xs font-medium hover:bg-muted">
              Ver Alertas
            </Link>
          </>
        ) : null}
      </div>
    </section>
  );
}
