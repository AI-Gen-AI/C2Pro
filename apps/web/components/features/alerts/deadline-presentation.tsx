/** Test Suite ID: JV1-DEADLINE-ALERTS-API */
import type {
  AlertSeverity,
  DeadlineDisplayStatus,
  DeadlineForecastStatus,
} from "@/lib/alerts/deadlines-api";

export const USER_STATES = {
  unvalidated: "Sin validar",
  onTrack: "En plazo",
  atRisk: "En riesgo",
  fulfilled: "Cumplido",
} as const;
export const SOURCE_LABELS = {
  c2pro: "Validado por C2Pro",
  schedule: "En riesgo según cronograma",
  unvalidated: "Sin validar",
} as const;
export const SEVERITY_LABELS: Record<AlertSeverity, string> = {
  low: "baja",
  medium: "media",
  high: "alta",
  critical: "crítica",
};
export const UNRESOLVED_LABELS = new Map([
  [
    "relative_to_event",
    "Depende de una fecha de referencia aún sin confirmar.",
  ],
  ["ambiguous_multiple_dates", "La cláusula contiene varias fechas posibles."],
  ["invalid_calendar_date", "La fecha de la cláusula no es válida."],
]);
export type UserState = keyof typeof USER_STATES;
export type DeadlineStatusChange = { value: UserState; comment: string | null };
export type DeadlineEscalation = {
  id: string;
  date: string;
  from: AlertSeverity | null;
  to: AlertSeverity | null;
  timestamp?: string;
};
export type DeadlineAlert = {
  id: string;
  dueDate: string | null;
  daysRemaining?: number | null;
  severity: AlertSeverity | null;
  displayStatus?: DeadlineDisplayStatus;
  forecastStatus?: DeadlineForecastStatus | null;
  status:
    | { source: keyof typeof SOURCE_LABELS }
    | ({ source: "user" } & DeadlineStatusChange);
  unresolvedReason?: string | null;
  alertId?: string;
  escalations?: readonly DeadlineEscalation[];
  evidence?: {
    clause?: string;
    page: number;
    pageEnd?: number;
    quote: string;
    href?: string;
  };
};

// A number must introduce the cited text; a number mentioned in the quote
// (including a date or a cross-reference) does not identify its clause.
const NUMBERED_CITATION = /^(\d+(?:\.\d+)+)[ \t]+(?=\p{Lu})/u;
const DEADLINE_LABELS = [
  [/\b(?:structural milestone|hito estructural)\b/i, "Hito estructural"],
  [
    /\b(?:practical completion|completion date|(?:fin|finalizaci[oó]n) de (?:la )?obra)\b/i,
    "Fin de obra",
  ],
  [/\b(?:commencement date|inicio de (?:la )?obra)\b/i, "Inicio de obra"],
  [/\b(?:milestone|hito)\b/i, "Hito contractual"],
  [/\b(?:deliver(?:y|ed)?|entrega(?:r[aá]n?)?)\b/i, "Entrega contractual"],
] as const;

export function deadlineHeading(evidence: DeadlineAlert["evidence"]) {
  const quote = evidence?.quote.trimStart() ?? "";
  const clause = NUMBERED_CITATION.exec(quote)?.[1] ?? evidence?.clause;
  const citation = clause ? `Cláusula ${clause}` : null;
  const label =
    DEADLINE_LABELS.find(([pattern]) => pattern.test(quote))?.[1] ??
    "Plazo contractual";
  return { title: citation ? `${label} · ${citation}` : label, citation };
}

const dateFormatter = new Intl.DateTimeFormat("es-ES", {
  dateStyle: "long",
  timeZone: "UTC",
});

export function calendarDate(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ||
    date.toISOString().slice(0, 10) !== value
    ? null
    : date;
}
export function DateLabel({ value }: { value: string }) {
  const date = calendarDate(value);
  return date ? (
    <time dateTime={value}>{dateFormatter.format(date)}</time>
  ) : (
    "Fecha no disponible"
  );
}
export function daysRemainingFor(alert: DeadlineAlert, today?: string) {
  if (!alert.dueDate) return null;
  if (alert.daysRemaining !== undefined) return alert.daysRemaining;
  const due = calendarDate(alert.dueDate);
  const asOf = today ? calendarDate(today) : null;
  return due && asOf ? (due.getTime() - asOf.getTime()) / 86_400_000 : null;
}
export function daysLabel(days: number | null, fulfilled: boolean) {
  if (days === null) return null;
  const duration = Math.abs(days) === 1 ? "1 día" : `${Math.abs(days)} días`;
  if (fulfilled)
    return days < 0 ? `Hace ${duration}` : days > 0 ? `En ${duration}` : "Hoy";
  return days < 0
    ? `Venció hace ${duration}`
    : days === 0
      ? "Vence hoy"
      : days === 1
        ? "Queda 1 día"
        : `Quedan ${duration}`;
}

export const FILTER_LABELS = {
  overdue: "Vencido sin confirmar",
  fulfilled: "Cumplido",
  onTrack: "En plazo",
  atRisk: "En riesgo",
  ...SOURCE_LABELS,
} as const;
export type StatusKey = keyof typeof FILTER_LABELS;
const SERVER_STATUS_KEYS: Record<DeadlineDisplayStatus, StatusKey> = {
  vencido_sin_confirmar: "overdue",
  completed: "fulfilled",
  on_track: "onTrack",
  at_risk: "atRisk",
  validated_by_c2pro: "c2pro",
  at_risk_by_schedule: "schedule",
  unvalidated: "unvalidated",
};
export const FORECAST_LABELS: Record<DeadlineForecastStatus, string> = {
  on_track: "En plazo",
  at_risk: "En riesgo",
};
export function statusKey(
  alert: DeadlineAlert,
  days: number | null,
): StatusKey {
  if (alert.displayStatus !== undefined)
    return SERVER_STATUS_KEYS[alert.displayStatus];
  // The standalone preview has no API response.
  const { status } = alert;
  if (status.source === "user" && status.value === "fulfilled")
    return "fulfilled";
  if (days !== null && days < 0) return "overdue";
  if (status.source === "user") return status.value;
  // The preview follows the API: a due-today proposal remains visible.
  return days !== null && days >= 0 ? status.source : "unvalidated";
}
