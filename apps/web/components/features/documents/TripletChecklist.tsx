"use client";

import Link from "next/link";
import { AlertTriangle, CheckCircle2, Clock, FileText, Upload } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { DocumentType } from "@/lib/api/generated/models";
import type { DocumentInfo } from "@/types/document";
import { selectiveStatusLabel } from "@/lib/pilot-review/selective-status";

export type TripletSlotType = Extract<DocumentType, "contract" | "budget" | "schedule">;
/**
 * `analyzed`: a B1 (selective review) contract. Its findings exist and are decided one by one, so it is present for
 * coherence purposes and is never "pending approval".
 */
export type TripletSlotState =
  | "missing"
  | "processing"
  | "stored_for_review"
  | "awaiting_approval"
  | "analyzed"
  | "ready"
  | "error";

export type TripletSlot = {
  type: TripletSlotType;
  label: string;
  state: TripletSlotState;
};

export type TripletChecklistState = {
  slots: TripletSlot[];
  complete: boolean;
};

const REQUIRED_SLOTS: Array<{ type: TripletSlotType; label: string }> = [
  { type: "contract", label: "Contrato" },
  { type: "budget", label: "Presupuesto" },
  { type: "schedule", label: "Cronograma" },
];

/**
 * A document whose analysis finished and waits for a human decision: not evaluated, not failed. It is the
 * user-facing lifecycle state (`lifecycleStatus`); the legacy polling `status` of such a document still reads
 * "processing".
 */
function isAwaitingApprovalStatus(status: unknown): boolean {
  return String(status ?? "").toLowerCase() === "review_required";
}

function isReadyStatus(status: unknown): boolean {
  return ["analyzed", "parsed"].includes(String(status ?? "").toLowerCase());
}

/**
 * A document whose processing or analysis ended in a fault, or whose automatic retry was
 * exhausted (`failed_retryable`). It is never "in process": the summary has to show the same
 * failure the document row shows, or the two views contradict each other.
 */
function isFailedStatus(document: Pick<DocumentInfo, "status" | "lifecycleStatus">): boolean {
  const lifecycle = String(document.lifecycleStatus ?? "").toLowerCase();
  return (
    lifecycle === "failed_retryable" ||
    lifecycle === "error" ||
    String(document.status ?? "").toLowerCase() === "error"
  );
}

export function deriveTripletChecklist(
  documents: Pick<DocumentInfo, "type" | "status" | "lifecycleStatus">[],
  options: { selective?: boolean } = {},
): TripletChecklistState {
  const slots = REQUIRED_SLOTS.map(({ type, label }) => {
    const matchingDocuments = documents.filter((document) => document.type === type);
    const hasReadyDocument = matchingDocuments.some((document) =>
      isReadyStatus(document.status),
    );

    return {
      type,
      label,
      state: hasReadyDocument
        ? "ready"
        : matchingDocuments.some((document) => isAwaitingApprovalStatus(document.lifecycleStatus))
          ? options.selective && type === "contract" ? "analyzed" : "awaiting_approval"
          : matchingDocuments.length === 0
            ? "missing"
            : matchingDocuments.every((document) => document.status === "stored_for_review")
              ? "stored_for_review"
              : matchingDocuments.some((document) => isFailedStatus(document))
                ? "error"
                : "processing",
    } satisfies TripletSlot;
  });

  return {
    slots,
    complete: slots.every((slot) => slot.state === "ready" || slot.state === "analyzed"),
  };
}

type TripletChecklistProps = {
  documents: DocumentInfo[];
  /** B1 run: a contract awaiting approval is shown as analysed. */
  selective?: boolean;
  /** B1 run: decisions still pending, shown next to the analysed contract. */
  pendingDecisions?: number | null;
  compact?: boolean;
  coherenceHref?: string;
  onUploadType?: (type: TripletSlotType) => void;
  onEvaluateCoherence?: () => void;
  evaluatePending?: boolean;
};

export function stateLabel(state: TripletSlotState): string {
  if (state === "ready") return "Listo";
  if (state === "error") return "Error";
  if (state === "analyzed") return "Análisis completado";
  if (state === "processing") return "En proceso";
  if (state === "stored_for_review") return "Fuente guardada";
  if (state === "awaiting_approval") return "Pendiente de aprobación";
  return "No subido";
}

function slotText(slot: TripletSlot, pendingDecisions: number | null | undefined): string {
  return slot.state === "analyzed" ? selectiveStatusLabel(pendingDecisions) : stateLabel(slot.state);
}

/** One sentence per document type whose processing failed; null when nothing failed. */
export function failedSourcesNotice(checklist: TripletChecklistState): string | null {
  const failed = checklist.slots.filter((slot) => slot.state === "error");
  if (failed.length === 0) return null;
  const names = failed.map((slot) => `el ${slot.label.toLowerCase()}`).join(" y ");
  const plural = failed.length > 1;
  return `${names.charAt(0).toUpperCase()}${names.slice(1)} ${plural ? "no se pudieron analizar" : "no se pudo analizar"}. Revisa ${plural ? "los documentos" : "el documento"} en Documentos: mientras siga en error, la fuente no cuenta como analizada y no se evalúa la coherencia.`;
}

/** One sentence per document type that waits for a decision; null when nothing does. */
export function awaitingApprovalNotice(checklist: TripletChecklistState): string | null {
  const waiting = checklist.slots.filter((slot) => slot.state === "awaiting_approval");
  if (waiting.length === 0) return null;
  const names = waiting.map((slot) => `el ${slot.label.toLowerCase()}`).join(" y ");
  const plural = waiting.length > 1;
  return `${names.charAt(0).toUpperCase()}${names.slice(1)} ${plural ? "están pendientes" : "está pendiente"} de aprobación: no se evalúa nada y no se genera ningún índice hasta que un revisor ${plural ? "los" : "lo"} apruebe en Revisión.`;
}

function stateVariant(state: TripletSlotState) {
  if (state === "error") return "destructive";
  if (state === "ready" || state === "analyzed") return "default";
  if (state === "processing" || state === "awaiting_approval") return "secondary";
  return "outline";
}

function SlotIcon({ state }: { state: TripletSlotState }) {
  if (state === "error") {
    return <AlertTriangle className="h-4 w-4 text-destructive" />;
  }

  if (state === "ready" || state === "analyzed") {
    return <CheckCircle2 className="h-4 w-4 text-primary" />;
  }

  if (state === "processing" || state === "awaiting_approval") {
    return <Clock className="h-4 w-4 text-muted-foreground" />;
  }

  return <FileText className="h-4 w-4 text-muted-foreground" />;
}

export function TripletChecklist({
  documents,
  selective = false,
  pendingDecisions,
  compact = false,
  coherenceHref,
  onUploadType,
  onEvaluateCoherence,
  evaluatePending = false,
}: TripletChecklistProps) {
  const checklist = deriveTripletChecklist(documents, { selective });
  const notice = awaitingApprovalNotice(checklist);
  const failedNotice = failedSourcesNotice(checklist);

  if (compact) {
    return (
      <section className="rounded-lg border bg-card p-4" aria-label="Documentos para evaluar la coherencia">
        <div className="mb-3 flex items-center justify-between gap-3">
          <h2 className="text-sm font-semibold">Documentos para evaluar la coherencia</h2>
          <Badge variant={checklist.complete ? "default" : "outline"}>
            {checklist.complete ? "Completa" : "Incompleta"}
          </Badge>
        </div>
        <div className="grid gap-2 sm:grid-cols-3">
          {checklist.slots.map((slot) => (
            <div key={slot.type} className="flex items-center gap-2 text-sm">
              <SlotIcon state={slot.state} />
              <span>
                {slot.label}: {slotText(slot, pendingDecisions).toLowerCase()}
              </span>
            </div>
          ))}
        </div>
        {failedNotice ? (
          <p role="status" data-testid="triplet-failed" className="mt-3 text-sm text-destructive">
            {failedNotice}
          </p>
        ) : null}
        {notice ? (
          <p role="status" data-testid="triplet-awaiting-approval" className="mt-3 text-sm text-amber-900">
            {notice}
          </p>
        ) : null}
      </section>
    );
  }

  if (checklist.complete) {
    return (
      <section className="flex flex-col gap-3 rounded-2xl border bg-card/80 p-4 shadow-sm sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-3">
          <CheckCircle2 className="h-5 w-5 text-primary" />
          <div>
            <h2 className="text-sm font-semibold">
              Documentos disponibles para evaluar la coherencia
            </h2>
            <p className="text-sm text-muted-foreground">
              La evidencia del contrato, el presupuesto y el cronograma está lista.
            </p>
          </div>
        </div>
        {onEvaluateCoherence ? (
          <Button
            type="button"
            onClick={onEvaluateCoherence}
            disabled={evaluatePending}
            className="rounded-xl"
          >
            {evaluatePending ? "Evaluando..." : "Evaluar coherencia"}
          </Button>
        ) : coherenceHref ? (
          <Button asChild variant="outline" className="rounded-xl">
            <Link href={coherenceHref}>Abrir coherencia</Link>
          </Button>
        ) : null}
      </section>
    );
  }

  return (
    <section className="rounded-2xl border bg-card/80 p-4 shadow-sm" aria-label="Documentos para evaluar la coherencia">
      <div className="mb-4 flex flex-col gap-1">
        <h2 className="text-sm font-semibold">Documentos para evaluar la coherencia</h2>
        <p className="text-sm text-muted-foreground">
          Puedes revisar el contrato por separado. Añade el presupuesto y el cronograma para evaluar la coherencia.
        </p>
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        {checklist.slots.map((slot) => (
          <div key={slot.type} className="rounded-xl border bg-background/80 p-3">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <SlotIcon state={slot.state} />
                <span className="font-medium">{slot.label}</span>
              </div>
              <Badge variant={stateVariant(slot.state)}>{slotText(slot, pendingDecisions)}</Badge>
            </div>
            {slot.state === "missing" ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="mt-3 rounded-xl"
                onClick={() => onUploadType?.(slot.type)}
              >
                <Upload className="mr-2 h-4 w-4" />
                Subir {slot.label.toLowerCase()}
              </Button>
            ) : null}
          </div>
        ))}
      </div>
      {failedNotice ? (
        <p
          role="status"
          data-testid="triplet-failed"
          className="mt-4 rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive"
        >
          {failedNotice}
        </p>
      ) : null}
      {notice ? (
        <p
          role="status"
          data-testid="triplet-awaiting-approval"
          className="mt-4 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900"
        >
          {notice}
        </p>
      ) : null}
    </section>
  );
}
