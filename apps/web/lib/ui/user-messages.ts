/**
 * User-facing wording for failures and backend enums. Raw error text (usually English, sometimes with codes or
 * stack-like detail) is never shown as the message: it is mapped to a generic Spanish sentence. The raw text can be
 * offered separately as collapsed technical detail for administrators (see `TechnicalDetail`).
 */

import { REQUEST_TIMEOUT_MESSAGE, isRequestTimeoutError } from "@/lib/api/auth-refresh";

function statusOf(error: unknown): number | null {
  if (!error || typeof error !== "object") return null;
  const record = error as { status?: unknown; response?: { status?: unknown } | null; message?: unknown };
  for (const candidate of [record.status, record.response?.status]) {
    if (typeof candidate === "number" && candidate >= 100 && candidate < 600) return candidate;
  }
  if (typeof record.message === "string") {
    const match = record.message.match(/\b(?:status(?: code)?|HTTP)\s*(\d{3})\b/i) ?? record.message.match(/^(\d{3})\b/);
    if (match) return Number(match[1]);
  }
  return null;
}

function isNetworkFailure(error: unknown): boolean {
  const message = error instanceof Error ? error.message : typeof error === "string" ? error : "";
  return /network|failed to fetch|fetch failed|econn|timeout|timed out|offline|connection/i.test(message);
}

/** A generic Spanish sentence for a failure. `fallback` says what could not be done ("No se pudo guardar la decisión"). */
export function friendlyError(error: unknown, fallback: string): string {
  if (isRequestTimeoutError(error)) return REQUEST_TIMEOUT_MESSAGE;
  const status = statusOf(error);
  if (status === 401 || status === 403) return `${fallback}. No tienes permiso para hacerlo o tu sesión ha caducado.`;
  if (status === 404) return `${fallback}. No se ha encontrado lo que buscabas.`;
  if (status === 409 || status === 412) return `${fallback}. Los datos han cambiado mientras trabajabas: actualiza la página e inténtalo de nuevo.`;
  if (status === 400 || status === 422) return `${fallback}. La petición no es válida: revisa los datos.`;
  if (status === 429) return `${fallback}. Hay demasiadas peticiones: espera un momento e inténtalo de nuevo.`;
  if (status !== null && status >= 500) return `${fallback}. El servidor ha tenido un problema: inténtalo de nuevo en unos minutos.`;
  if (isNetworkFailure(error)) return `${fallback}. No hay conexión con el servidor: comprueba tu conexión e inténtalo de nuevo.`;
  return `${fallback}. Inténtalo de nuevo en unos minutos.`;
}

/** The raw error text for diagnostics, or null when there is none. */
export function technicalText(error: unknown): string | null {
  if (error instanceof Error) return error.message.trim() || error.name;
  if (typeof error === "string") return error.trim() || null;
  return null;
}

const PROJECT_STATUS_LABEL: Record<string, string> = {
  active: "Activo",
  draft: "Borrador",
  archived: "Archivado",
  paused: "En pausa",
  completed: "Completado",
  closed: "Cerrado",
  on_hold: "En pausa",
  analyzing: "En análisis",
  pending: "Pendiente",
};

/** Spanish label for a backend status/enum value; unknown values read as "Sin clasificar", never as raw codes. */
export function statusLabelEs(value: string | null | undefined): string {
  if (!value) return "Sin clasificar";
  return PROJECT_STATUS_LABEL[value.trim().toLowerCase()] ?? "Sin clasificar";
}

const SEVERITY_LABEL: Record<string, string> = {
  critical: "Crítica", high: "Alta", medium: "Media", low: "Baja",
  critica: "Crítica", alta: "Alta", media: "Media", baja: "Baja",
};

/** Spanish severity for a backend value; unknown values read as "Sin evaluar". */
export function severityLabelEs(value: string | null | undefined): string {
  return (value && SEVERITY_LABEL[value.trim().toLowerCase()]) || "Sin evaluar";
}

const ALERT_STATUS_LABEL: Record<string, string> = {
  open: "Abierta", acknowledged: "Revisada", resolved: "Resuelta", dismissed: "Descartada", rejected: "Rechazada",
  approved: "Aprobada", pending: "Pendiente",
};

export function alertStatusLabelEs(value: string | null | undefined): string {
  return (value && ALERT_STATUS_LABEL[value.trim().toLowerCase()]) || "Sin clasificar";
}

const VALIDATION_STATUS_LABEL: Record<string, string> = {
  pending: "Pendiente", approved: "Aprobado", rejected: "Rechazado", validated: "Validado", unvalidated: "Sin validar",
};

export function validationStatusLabel(value: string | null | undefined): string {
  return (value && VALIDATION_STATUS_LABEL[value.trim().toLowerCase()]) || "Pendiente";
}

const ENTITY_TYPE_LABEL: Record<string, string> = {
  party: "Parte", organization: "Organización", person: "Persona", date: "Fecha", amount: "Importe", money: "Importe",
  clause: "Cláusula", deadline: "Plazo", obligation: "Obligación", penalty: "Penalización", location: "Lugar",
  document: "Documento", other: "Otro",
};

export function entityTypeLabel(value: string | null | undefined): string {
  return (value && ENTITY_TYPE_LABEL[value.trim().toLowerCase()]) || "Otro";
}
