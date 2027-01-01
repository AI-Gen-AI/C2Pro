/**
 * Test Suite ID: TS-P0D-REPORT-UI-001
 * Labels and formatting for the Current State Report.
 */

/** Shared honest-null wording: unknown is never rendered as 0 or 0%. */
export const UNKNOWN_LABEL = "Desconocido / evidencia insuficiente";

/** Canonical Health category states; anything unrecognised is shown as unknown, never as evidence. */
export const HEALTH_STATE_LABELS: Record<string, string> = {
  present: "Evidencia encontrada",
  insufficient_evidence: UNKNOWN_LABEL,
};

export function healthStateLabel(state: string): string {
  return HEALTH_STATE_LABELS[state] ?? UNKNOWN_LABEL;
}

export const SECTION_LABELS: Record<string, string> = {
  executive_summary: "Resumen",
  documents: "Documentos",
  health: "Salud del proyecto",
  missing_evidence: "Evidencia que falta",
  coherence: "Coherencia",
  alerts: "Alertas",
  source_discrepancies: "Discrepancias · provisional",
  decision_proposals: "Propuestas de decisión · requieren revisión",
  hitl: "Pendientes de decisión",
  budget: "Presupuesto",
  wbs: "Desglose (WBS)",
  stakeholders: "Partes interesadas",
  raci: "RACI",
  risks: "Riesgos",
  obligations: "Obligaciones",
  schedule: "Cronograma",
  evidence_quality: "Calidad de la evidencia",
};

export const STATUS_LABELS: Record<string, string> = {
  available: "Disponible",
  empty: "Sin registros",
  unavailable: "No disponible",
  not_modeled: "Aún no modelado",
  error: "No se pudo cargar",
};

export const STATUS_CLASSES: Record<string, string> = {
  available:
    "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200",
  empty: "border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300",
  unavailable:
    "border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300",
  not_modeled:
    "border-dashed border-slate-300 bg-transparent text-slate-600 dark:border-slate-700 dark:text-slate-400",
  error: "border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200",
};

export const TIER_LABELS: Record<string, string> = {
  strong_linked: "Vínculo sólido con la fuente",
  weak_linked: "Vínculo débil con la fuente",
  unlinked: "Sin vínculo con la fuente",
  unavailable: "Sin datos para evaluar",
};

export const TIER_CLASSES: Record<string, string> = {
  strong_linked:
    "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200",
  weak_linked: "border-sky-200 bg-sky-50 text-sky-800 dark:border-sky-900 dark:bg-sky-950 dark:text-sky-200",
  unlinked: "border-slate-300 bg-slate-50 text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300",
  unavailable: "border-dashed border-slate-300 bg-transparent text-muted-foreground dark:border-slate-700",
};

export const LEVEL_LABELS: Record<string, string> = {
  critical: "Crítico",
  warning: "Aviso",
  info: "Información",
};

export const LEVEL_CLASSES: Record<string, string> = {
  critical: "border-red-200 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200",
  warning: "border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200",
  info: "border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300",
};

/**
 * Document lifecycle in the Documents tab's words. "Analyzed" is used only for documents whose
 * analysis completed; parsed and analysis-pending documents are named as such.
 */
export const DOCUMENT_STATUS_LABELS: Record<string, string> = {
  uploaded: "Subido",
  processing: "En proceso",
  parsed: "Leído",
  analysis_pending: "Análisis pendiente",
  analyzed: "Analizado",
  error: "Error",
};

export function documentStatusLabel(status: string): string {
  return DOCUMENT_STATUS_LABELS[status] ?? humanize(status);
}

export function sectionLabel(key: string): string {
  return SECTION_LABELS[key] ?? key;
}

/** The document register is itself the source record, not a clause link. */
export function tierLabel(sectionKey: string, tier: string): string {
  if (sectionKey === "documents" && tier === "strong_linked") {
    return "Registro del documento de origen";
  }
  return TIER_LABELS[tier] ?? tier;
}

export function formatDateTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat("es-ES", { dateStyle: "medium", timeStyle: "short" }).format(date);
}

export function formatDate(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat("es-ES", { dateStyle: "medium" }).format(date);
}

export function formatMoney(value: string | number, currency: string): string {
  const amount = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(amount)) {
    return String(value);
  }
  return new Intl.NumberFormat("es-ES", { style: "currency", currency }).format(amount);
}

export function formatScore(score: number | null | undefined): string {
  return score === null || score === undefined ? UNKNOWN_LABEL : String(Math.round(score));
}

/** Spanish for the plain-word codes the backend reports (severities, document types, domains). */
const HUMAN_VALUES: Record<string, string> = {
  critical: "Crítica",
  high: "Alta",
  medium: "Media",
  low: "Baja",
  contract: "Contrato",
  budget: "Presupuesto",
  schedule: "Cronograma",
  technical_spec: "Especificación técnica",
  specification: "Especificación",
  drawing: "Plano",
  other: "Otro",
  scope: "Alcance",
  quality: "Calidad",
  time: "Plazo",
  technical: "Técnico",
  legal: "Legal",
};

export function humanize(value: string): string {
  const known = HUMAN_VALUES[value.trim().toLowerCase()];
  if (known) {
    return known;
  }
  const spaced = value.replace(/_/g, " ").toLowerCase();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}
