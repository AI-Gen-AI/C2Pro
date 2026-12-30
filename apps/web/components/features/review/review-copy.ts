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
  unassessedSeverity: "Sin evaluar",
  proposedSeverityNote: "Propuesta de la IA sin validar: no es una severidad confirmada.",
  severityNote: "La severidad individual está pendiente de la evaluación del servidor.",
  undecided: "Sin decisión",
  saveDecision: "Registrar decisión",
  confidenceNotEvaluated: "No evaluada",
} as const;

/**
 * The review confidence as a 0..1 score, or null when it was not evaluated.
 * A literal 0 is an "unknown" routing sentinel unless the backend marks it as assessed;
 * a null, missing or non-finite value is never presented as a score.
 */
export function evaluatedReviewConfidence(item: {
  confidence?: number | null;
  item_data?: Record<string, unknown> | null;
}): number | null {
  const value = item.confidence;
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  const assessed = item.item_data?.["confidence_assessed"];
  return assessed === true || (assessed !== false && value > 0) ? value : null;
}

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

export type ProposedSeverityPresentation = { value: string; label: string; proposed: boolean };

/**
 * An AI-proposed severity, always labelled as such and never as a validated severity.
 * A missing, unknown or explicitly unassessed proposal reads "Sin evaluar".
 */
export function proposedSeverityPresentation(proposed: unknown): ProposedSeverityPresentation {
  const level = findingSeverity(proposed)?.toLocaleUpperCase("es-ES");
  if (level) return { value: level, label: `Severidad propuesta (IA): ${level}`, proposed: true };
  return { value: REVIEW_COPY.unassessedSeverity, label: REVIEW_COPY.unassessedSeverity, proposed: false };
}

/** Spanish line for a legacy (graph-gated) analysis review; the backend's own English reason stays in the technical details. */
export const LEGACY_REVIEW_REASON = "Este análisis requiere tu revisión antes de completarse";

const BACKEND_REASON_PATTERNS = [
  /^This document was flagged as high impact and requires human review before the analysis can complete\.?$/,
  /^This analysis requires human confirmation before it can complete\.?$/,
];

/** The backend's English reason, or null when `reason` is not one of the graph's known sentences. */
export function isBackendEnglishReason(reason: string | null | undefined): boolean {
  const text = reason?.trim();
  return Boolean(text && BACKEND_REASON_PATTERNS.some((pattern) => pattern.test(text)));
}

const BACKEND_MEANINGS: Array<[RegExp, string]> = [
  [
    /^Continue the analysis using this reviewed result\./,
    "Continúa el análisis con este resultado revisado. El documento se marcará como analizado cuando termine el procesamiento.",
  ],
  [
    /^Reject this result\./,
    "Rechaza este resultado. El documento requerirá corrección o un nuevo análisis antes de poder marcarse como analizado.",
  ],
];

/** Spanish text for the graph's English approve/reject helper lines; any other text is returned unchanged. */
export function localizeBackendMeaning(text: string | null): string | null {
  if (!text) return text;
  const trimmed = text.trim();
  return BACKEND_MEANINGS.find(([pattern]) => pattern.test(trimmed))?.[1] ?? text;
}
