/**
 * JV1-A30d: how an operational alert is presented to people.
 *
 * - Status: always a readable Spanish label; an unknown value is "Estado desconocido", never the raw enum.
 * - Severity: one source with the Review of the same finding. A finding-derived alert whose severity was
 *   never assessed shows "Sin evaluar"; an AI proposal is attributed as such. The stored placeholder
 *   ("low") is never shown as if it were an assessment.
 * - A score-withheld alert (AUDIT_INCOMPLETE) that is still active makes the Coherence Score unavailable.
 */

export type AlertSeverityLevel = "critical" | "high" | "medium" | "low";
export type AlertSeverityStatus = "ASSESSED" | "PROPOSED_UNVALIDATED" | "UNASSESSED";

export const SEVERITY_UNASSESSED_LABEL = "Sin evaluar";
export const UNKNOWN_STATUS_LABEL = "Estado desconocido";
export const SCORE_UNAVAILABLE_LABEL = "No disponible";
export const SCORE_WITHHELD_RULE_CODE = "AUDIT_INCOMPLETE";

const SEVERITY_LABELS: Record<AlertSeverityLevel, string> = {
  critical: "Crítica",
  high: "Alta",
  medium: "Media",
  low: "Baja",
};

/** Backend AlertStatus (open/acknowledged/resolved/dismissed) and review states (pending/approved/rejected). */
const STATUS_LABELS: Record<string, string> = {
  open: "Pendiente",
  pending: "Pendiente",
  acknowledged: "Aprobada",
  approved: "Aprobada",
  resolved: "Resuelta",
  dismissed: "Rechazada",
  rejected: "Rechazada",
};

const RULE_LABELS: Record<string, string> = {
  [SCORE_WITHHELD_RULE_CODE]: "Auditoría incompleta",
};

const INACTIVE_STATUSES = new Set(["resolved", "dismissed", "rejected"]);

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SENTINEL_PATTERN = /^__.+__$/;

export function severityLevel(value: unknown): AlertSeverityLevel | null {
  if (typeof value !== "string") return null;
  const key = value.trim().toLowerCase();
  return key in SEVERITY_LABELS ? (key as AlertSeverityLevel) : null;
}

export function alertStatusLabel(status: unknown): string {
  if (typeof status !== "string") return UNKNOWN_STATUS_LABEL;
  return STATUS_LABELS[status.trim().toLowerCase()] ?? UNKNOWN_STATUS_LABEL;
}

/** A readable label for a rule that deserves one (never the raw rule code). */
export function alertRuleLabel(ruleCode: unknown): string | null {
  return typeof ruleCode === "string" ? RULE_LABELS[ruleCode] ?? null : null;
}

export interface SeverityPresentation {
  label: string;
  /** Level used for colour/ordering; null when nothing was assessed or proposed. */
  level: AlertSeverityLevel | null;
  status: AlertSeverityStatus;
}

export function alertSeverityPresentation(input: {
  severity: unknown;
  severityStatus?: AlertSeverityStatus | null;
  severityProposed?: unknown;
}): SeverityPresentation {
  const status = input.severityStatus ?? "ASSESSED";
  if (status === "PROPOSED_UNVALIDATED") {
    const proposed = severityLevel(input.severityProposed);
    return proposed
      ? { label: `Propuesta (IA): ${SEVERITY_LABELS[proposed]}`, level: proposed, status }
      : { label: SEVERITY_UNASSESSED_LABEL, level: null, status: "UNASSESSED" };
  }
  if (status === "ASSESSED") {
    const level = severityLevel(input.severity);
    if (level) return { label: SEVERITY_LABELS[level], level, status };
  }
  return { label: SEVERITY_UNASSESSED_LABEL, level: null, status: "UNASSESSED" };
}

/** UUIDs and internal sentinels (e.g. "__AUDIT_INCOMPLETE__") are never shown to people. */
export function isInternalIdentifier(value: unknown): boolean {
  if (typeof value !== "string") return false;
  const text = value.trim();
  return UUID_PATTERN.test(text) || SENTINEL_PATTERN.test(text);
}

export function isActiveAlertStatus(status: unknown): boolean {
  return typeof status === "string" && !INACTIVE_STATUSES.has(status.trim().toLowerCase());
}

/** True when an active "Coherence Score withheld" alert exists: no score number may be shown alongside it. */
export function hasActiveScoreWithheldAlert(
  alerts: ReadonlyArray<{ rule_code?: string | null; status?: string | null }> | null | undefined,
): boolean {
  return (alerts ?? []).some(
    (alert) => alert.rule_code === SCORE_WITHHELD_RULE_CODE && isActiveAlertStatus(alert.status),
  );
}

export const COHERENCE_UNAVAILABLE_NOTE = "Índice de coherencia no disponible: faltan presupuesto y cronograma.";

/**
 * System / coherence-gating alerts (backend `rule_code` AUDIT_INCOMPLETE, message "Coherence Score withheld: ...")
 * describe the state of the evaluation, not a risk in the contract: they never belong in a findings list.
 */
export function isSystemGatingAlert(
  alert: { rule_code?: string | null; message?: string | null } | null | undefined,
): boolean {
  if (!alert) return false;
  return alert.rule_code === SCORE_WITHHELD_RULE_CODE || /^coherence score withheld/i.test(alert.message ?? "");
}
