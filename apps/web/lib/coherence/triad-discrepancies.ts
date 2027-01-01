/**
 * Cross-document ("triad") coherence discrepancies: contract vs budget vs schedule.
 *
 * Triad alerts are identified by their engine rule code (the backend's `rule_code`, set in
 * apps/api/src/coherence/cross_document/triad.py and comparators.py), NEVER by message text.
 * The Spanish copy is built from the alert's structured `coherence_facts` (amounts, dates, days, item name);
 * only an alert without facts falls back to its original message.
 */
import type { AlertResponse } from "@/lib/api/generated/models";
import {
  alertSeverityPresentation,
  type AlertSeverityLevel,
} from "@/lib/alerts/alert-presentation";
import {
  structuredSourcesOf,
  type StructuredSourceWire,
} from "@/lib/alerts/structured-sources";

export type DiscrepancyKind = "Importe" | "Alcance" | "Plazo" | "Hito";

/** Engine rule code -> discrepancy kind. Keep in step with the backend rule ids. */
const TRIAD_RULES: Record<string, DiscrepancyKind> = {
  "DET-CRS-CONBUD": "Importe",
  "DET-CRS-NEGMARGIN": "Importe",
  "ADV-SCOPE-EXCLUSION-PROVISIONAL": "Alcance",
  "DET-CRS-SCHDEAD": "Plazo",
  "ADV-SCHDEAD-PROVISIONAL": "Plazo",
  "ADV-MILESTONE-MISSING-PROVISIONAL": "Hito",
};

const INACTIVE_STATUSES = new Set(["resolved", "dismissed", "rejected"]);

/** Engine (coherence) rule codes: deterministic, advisory, cross-clause and LLM-gate rules. Review findings are not. */
const COHERENCE_RULE_PATTERN = /^(DET-|ADV-|CROSS-|R-[A-Z-]+-\d+$)/;

export function triadKindOfRule(ruleCode: unknown): DiscrepancyKind | null {
  return typeof ruleCode === "string" ? (TRIAD_RULES[ruleCode] ?? null) : null;
}

export function isTriadAlert(alert: {
  rule_code?: unknown;
  rule_id?: unknown;
}): boolean {
  return triadKindOfRule(alert.rule_code ?? alert.rule_id) !== null;
}

/** An alert produced by the coherence engine (not a contract-review finding). */
export function isCoherenceEngineAlert(alert: {
  rule_code?: unknown;
  finding_source?: unknown;
}): boolean {
  return (
    typeof alert.rule_code === "string" &&
    COHERENCE_RULE_PATTERN.test(alert.rule_code) &&
    alert.finding_source == null
  );
}

export function isProvisionalRule(ruleCode: unknown): boolean {
  return (
    typeof ruleCode === "string" &&
    ruleCode.startsWith("ADV-") &&
    ruleCode.endsWith("-PROVISIONAL")
  );
}

// ---------------------------------------------------------------- es-ES formatting

const PERCENT = new Intl.NumberFormat("es-ES", {
  style: "percent",
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
});

/** es-ES integer with "." thousands. Intl leaves 4-digit numbers ungrouped in es-ES, so group by hand. */
function groupThousands(value: number): string {
  const rounded = Math.round(Math.abs(value));
  const digits = String(rounded).replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${value < 0 && rounded !== 0 ? "−" : ""}${digits}`;
}

function currencySymbol(currency: string): string | null {
  try {
    const parts = new Intl.NumberFormat("es-ES", {
      style: "currency",
      currency,
    }).formatToParts(0);
    return parts.find((part) => part.type === "currency")?.value ?? null;
  } catch {
    return null;
  }
}

/** "15.350.000 €"; a currency that is not stated is never invented, so only the number is shown. */
export function formatMoney(value: number, currency?: string | null): string {
  const amount = groupThousands(value);
  const symbol =
    currency && /^[A-Z]{3}$/.test(currency) ? currencySymbol(currency) : null;
  return symbol ? `${amount}\u00a0${symbol}` : amount;
}

/** "3,7 %" from a fraction (0.037). */
export function formatPercent(fraction: number): string {
  return PERCENT.format(fraction);
}

/** ISO "2027-12-26" -> "26/12/2027". Anything that is not an exact calendar date is returned untouched. */
export function formatDate(iso: unknown): string {
  if (typeof iso !== "string") return "—";
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  return match ? `${match[3]}/${match[2]}/${match[1]}` : iso;
}

function days(n: number): string {
  return `${groupThousands(n)} ${n === 1 ? "día" : "días"}`;
}

// ---------------------------------------------------------------- rows

export interface DiscrepancyLink {
  label: string;
  href: string;
}

export interface DiscrepancyRow {
  id: string;
  kind: DiscrepancyKind;
  /** What the contract says. */
  contractText: string;
  /** What the budget or the schedule says. */
  otherText: string;
  /** Short difference, e.g. "+550.000 € (3,7 %)". */
  difference: string;
  /** One readable sentence. */
  sentence: string;
  severityLabel: string;
  severityLevel: AlertSeverityLevel | null;
  provisional: boolean;
  /** "Provisional" or "Detectada". */
  stateLabel: string;
  contractLink: DiscrepancyLink | null;
  excelLinks: DiscrepancyLink[];
}

type Facts = Record<string, unknown>;

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function str(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function truncate(text: string, max = 160): string {
  const clean = text.replace(/\s+/g, " ").trim();
  return clean.length > max ? `${clean.slice(0, max - 1)}…` : clean;
}

interface Texts {
  contractText: string;
  otherText: string;
  difference: string;
  sentence: string;
}

function amountTexts(facts: Facts): Texts | null {
  const contract = num(facts.contract_total);
  const budget = num(facts.budget_total);
  if (contract === null || budget === null || contract === 0) return null;
  const currency = str(facts.currency);
  const delta = budget - contract;
  const pct = formatPercent(Math.abs(delta) / Math.abs(contract));
  const sign = delta > 0 ? "+" : "−";
  const budgetText = formatMoney(budget, currency);
  const contractText = formatMoney(contract, currency);
  return {
    contractText: `Precio del contrato: ${contractText}`,
    otherText: `Presupuesto: ${budgetText}`,
    difference: `${sign}${formatMoney(Math.abs(delta), currency)} (${pct})`,
    sentence:
      delta > 0
        ? `El presupuesto (${budgetText}) supera el precio del contrato (${contractText}) en un ${pct}.`
        : `El presupuesto (${budgetText}) es inferior al precio del contrato (${contractText}) en un ${pct}.`,
  };
}

function deadlineTexts(facts: Facts): Texts | null {
  const deadline = str(facts.contract_deadline);
  const end = str(facts.schedule_end);
  const late = num(facts.days_late);
  if (!deadline || !end || late === null) return null;
  const duration = num(facts.duration_days);
  const start = str(facts.start);
  const submittedStart = facts.start_basis === "SUBMITTED_COMMENCEMENT";
  const contractText =
    duration !== null && start
      ? `Plazo de ${days(duration)} desde el inicio${submittedStart ? " (inicio tomado del cronograma)" : ""}: finalización el ${formatDate(deadline)}`
      : `Finalización contractual: ${formatDate(deadline)}`;
  return {
    contractText,
    otherText: `Cronograma presentado: finalización el ${formatDate(end)}${start && submittedStart ? ` (inicio ${formatDate(start)})` : ""}`,
    difference: `${days(late)} de retraso`,
    sentence: `El cronograma presentado termina el ${formatDate(end)}, ${days(late)} después del plazo contractual (${formatDate(deadline)}).`,
  };
}

function scopeTexts(facts: Facts, quote: string | null): Texts | null {
  const item = str(facts.item);
  if (!item) return null;
  return {
    contractText: quote
      ? `Exclusión expresa: «${truncate(quote)}»`
      : "Exclusión expresa en el contrato",
    otherText: `Partida del presupuesto: ${item}`,
    difference: "Posible partida fuera de alcance",
    sentence: `La partida «${item}» del presupuesto coincide con una exclusión expresa del contrato.`,
  };
}

function milestoneTexts(facts: Facts, quote: string | null): Texts | null {
  const milestone = str(facts.milestone);
  if (!milestone) return null;
  return {
    contractText: quote
      ? `Exige el hito ${milestone}: «${truncate(quote)}»`
      : `El contrato exige el hito ${milestone}`,
    otherText: "No aparece en el cronograma presentado",
    difference: "Hito no localizado",
    sentence: `El hito ${milestone} exigido por el contrato no aparece en el cronograma presentado.`,
  };
}

function textsFor(kind: DiscrepancyKind, alert: AlertResponse): Texts {
  const facts = (alert.coherence_facts ?? null) as Facts | null;
  const quote = str(alert.detection_evidence?.quote);
  let built: Texts | null = null;
  if (facts) {
    if (kind === "Importe" && facts.kind === "AMOUNT")
      built = amountTexts(facts);
    else if (kind === "Plazo" && facts.kind === "DEADLINE")
      built = deadlineTexts(facts);
    else if (kind === "Alcance" && facts.kind === "SCOPE")
      built = scopeTexts(facts, quote);
    else if (kind === "Hito" && facts.kind === "MILESTONE")
      built = milestoneTexts(facts, quote);
  }
  // No structured fields for this alert: keep the original message rather than inventing text.
  return (
    built ?? {
      contractText: quote ? `«${truncate(quote)}»` : "—",
      otherText: "—",
      difference: "—",
      sentence: alert.message,
    }
  );
}

function contractLinkOf(
  projectId: string,
  alert: AlertResponse,
): DiscrepancyLink | null {
  const evidence = alert.detection_evidence;
  const base = `/projects/${encodeURIComponent(projectId)}/evidence?documentId=`;
  const clauseId = alert.source_clause_id;
  const documentId = evidence?.source_document_id;
  if (clauseId && documentId) {
    return {
      label: "Ver en el contrato",
      href: `${base}${encodeURIComponent(documentId)}&highlightId=${encodeURIComponent(clauseId)}`,
    };
  }
  const source = evidence?.contract_source as
    Record<string, string> | null | undefined;
  if (source?.document_id) {
    return {
      label: "Ver en el contrato",
      href:
        `${base}${encodeURIComponent(source.document_id)}` +
        (source.revision_id
          ? `&revisionId=${encodeURIComponent(source.revision_id)}`
          : ""),
    };
  }
  if (documentId)
    return {
      label: "Ver en el contrato",
      href: `${base}${encodeURIComponent(documentId)}`,
    };
  return null;
}

function excelLinksOf(
  projectId: string,
  alert: AlertResponse,
): DiscrepancyLink[] {
  return structuredSourcesOf(
    alert.detection_evidence?.structured_sources as
      StructuredSourceWire[] | undefined,
  ).map((source) => ({
    label: "Ver fila del Excel",
    href:
      `/projects/${encodeURIComponent(projectId)}/evidence?documentId=${encodeURIComponent(source.documentId)}` +
      `&revisionId=${encodeURIComponent(source.revisionId)}&locator=${encodeURIComponent(source.sourceLocator)}` +
      (source.blobSha256
        ? `&expectedHash=${encodeURIComponent(source.blobSha256)}`
        : ""),
  }));
}

const SEVERITY_ORDER: Record<string, number> = {
  critical: 0,
  high: 1,
  medium: 2,
  low: 3,
};
const KIND_ORDER: Record<DiscrepancyKind, number> = {
  Importe: 0,
  Plazo: 1,
  Alcance: 2,
  Hito: 3,
};

/** ONLY the cross-document triad alerts that are still active, most severe first. */
export function buildTriadDiscrepancies(
  alerts: AlertResponse[],
  projectId: string,
): DiscrepancyRow[] {
  const rows: DiscrepancyRow[] = [];
  for (const alert of alerts) {
    const kind = triadKindOfRule(alert.rule_code);
    if (
      kind === null ||
      INACTIVE_STATUSES.has(String(alert.status).toLowerCase())
    )
      continue;
    const severity = alertSeverityPresentation({
      severity: alert.severity,
      severityStatus: alert.severity_status,
      severityProposed: alert.severity_proposed,
    });
    const provisional = isProvisionalRule(alert.rule_code);
    rows.push({
      id: alert.id,
      kind,
      ...textsFor(kind, alert),
      severityLabel: severity.label,
      severityLevel: severity.level,
      provisional,
      stateLabel: provisional ? "Provisional" : "Detectada",
      contractLink: contractLinkOf(projectId, alert),
      excelLinks: excelLinksOf(projectId, alert),
    });
  }
  return rows.sort(
    (a, b) =>
      (SEVERITY_ORDER[a.severityLevel ?? ""] ?? 4) -
        (SEVERITY_ORDER[b.severityLevel ?? ""] ?? 4) ||
      KIND_ORDER[a.kind] - KIND_ORDER[b.kind],
  );
}

// ---------------------------------------------------------------- category evidence

/**
 * A category score of null, or of exactly 0, is "no evidence": the engine floors every computed score at
 * min_score = 5 (apps/api/src/coherence/config.py), so a real assessment can never be 0.
 */
export function categoryHasEvidence(
  score: number | null | undefined,
): score is number {
  return typeof score === "number" && Number.isFinite(score) && score > 0;
}
