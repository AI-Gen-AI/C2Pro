import type { FindingDecisionAction } from "@/lib/api/generated/models/findingDecisionAction";

export const REVIEW_COPY = {
  actions: {
    CONFIRMED: { button: "Confirmar hallazgo", state: "Hallazgo confirmado" },
    DISMISSED: { button: "Descartar", state: "Descartado" },
    NEEDS_INFO: { button: "Pedir información", state: "Información solicitada" },
    CORRECTION_PROPOSED: { button: "Corregir", state: "Corrección propuesta" },
  } satisfies Record<FindingDecisionAction, { button: string; state: string }>,
  final: "Cerrar revisión y aprobar análisis",
  warning: "La IA puede equivocarse: compara su interpretación con la cita antes de decidir.",
  pendingSeverity: "Pendiente de evaluar",
  severityNote: "La severidad individual está pendiente de la evaluación del servidor.",
  undecided: "Sin decisión",
  saveDecision: "Registrar decisión",
} as const;

export function optionalReviewText(value: unknown): string | null {
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  if (typeof value !== "string") return null;
  const text = value.trim();
  if (!text || /^(?:not assessed|not quantified|no specific mitigation)(?: (?:in the candidate|supplied))?\.?$/i.test(text)) return null;
  return text;
}

export function findingSeverity(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const labels: Record<string, string> = {
    CRITICAL: "Crítica", HIGH: "Alta", MEDIUM: "Media", LOW: "Baja",
  };
  return labels[value.trim().toUpperCase()] ?? null;
}
