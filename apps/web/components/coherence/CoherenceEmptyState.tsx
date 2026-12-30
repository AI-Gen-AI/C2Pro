/**
 * CoherenceEmptyState — ADR-009 §18 / §2.8 mandate.
 *
 * Rendered whenever `coherence_score === null`. NEVER renders a fallback "0"
 * or red destructive styling — those are reserved for validated incoherence.
 * Uses neutral/amber tokens to signal that evidence is pending.
 */
import Link from "next/link";

const REASON_COPY: Record<string, string> = {
  insufficient_active_weight:
    "Todavía no hay suficientes categorías con evidencia válida para calcular un índice global fiable.",
  pending_documents:
    "Sube los documentos del proyecto para empezar el análisis.",
  no_v1_data:
    "Este proyecto aún no tiene ninguna evaluación de coherencia previa.",
  contract_pending_approval:
    "El contrato está pendiente de aprobación. No se ha evaluado nada y no habrá índice hasta que se decida.",
  contract_rejected:
    "Se rechazó el contrato. No se ha evaluado nada: sube y aprueba uno nuevo para obtener el índice.",
  not_evaluated:
    "Este proyecto aún no se ha evaluado. No existe ningún índice y no se supone ninguno.",
  scored_categories_only:
    "La coherencia se ha calculado solo con las categorías que alcanzan el umbral de evidencia.",
};

export interface CoherenceEmptyStateProps {
  reason?: string | null;
  projectId: string;
}

export function CoherenceEmptyState({ reason, projectId }: CoherenceEmptyStateProps) {
  const detail =
    (reason && REASON_COPY[reason]) ||
    "Sube los documentos que faltan para calcular la coherencia del proyecto.";

  return (
    <section
      data-testid="coherence-empty-state"
      className="flex flex-col items-start gap-3 rounded-md border border-amber-300/60 bg-amber-50/60 p-6 text-amber-900 dark:border-amber-700/40 dark:bg-amber-950/30 dark:text-amber-100"
      role="status"
      aria-live="polite"
    >
      <h2 className="text-lg font-semibold">Evidencia pendiente</h2>
      <p className="text-sm leading-relaxed">{detail}</p>
      {reason ? (
        <p className="text-xs uppercase tracking-wider text-amber-800/70 dark:text-amber-200/70">
          Motivo: <span data-testid="empty-state-reason">{reason}</span>
        </p>
      ) : null}
      <Link
        data-testid="empty-state-cta"
        href={`/projects/${projectId}/documents`}
        className="mt-2 inline-flex items-center rounded-md bg-amber-900 px-3 py-1.5 text-sm font-medium text-amber-50 transition-colors hover:bg-amber-800 dark:bg-amber-100 dark:text-amber-900 dark:hover:bg-amber-200"
      >
        Subir los documentos que faltan
      </Link>
    </section>
  );
}
