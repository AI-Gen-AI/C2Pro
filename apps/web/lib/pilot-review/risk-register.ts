/**
 * Risk register: the filter / sort / status rules of the table every pilot screen shares (Resumen, Alertas, Revisión).
 * Pure functions over `PilotFinding`; nothing here decides or validates a finding.
 */
import { controlName } from "./epc-controls";
import {
  AUTO_ACCEPTED_LABEL,
  compareFindings,
  FINDING_TYPE_LABEL,
  GRAVEDADES,
  needsDecision,
  severityRank,
  type FindingType,
  type Gravedad,
  type PilotFinding,
} from "./findings";

export type RowStatus = "NEEDS_DECISION" | "PROPOSED" | "AUTO_ACCEPTED" | "CONFIRMED" | "DISMISSED";

export const ROW_STATUSES: readonly RowStatus[] = ["NEEDS_DECISION", "PROPOSED", "AUTO_ACCEPTED", "CONFIRMED", "DISMISSED"];

export const ROW_STATUS_LABEL: Record<RowStatus, string> = {
  NEEDS_DECISION: "Requiere tu decisión",
  PROPOSED: "Propuesto por IA",
  AUTO_ACCEPTED: AUTO_ACCEPTED_LABEL,
  CONFIRMED: "Confirmado",
  DISMISSED: "No procede",
};

export function rowStatus(finding: PilotFinding): RowStatus {
  if (finding.decision === "CONFIRMED") return finding.acceptanceSource === "AUTO_C2PRO" ? "AUTO_ACCEPTED" : "CONFIRMED";
  if (finding.decision === "REJECTED" || finding.decision === "DISMISSED") return "DISMISSED";
  return needsDecision(finding) ? "NEEDS_DECISION" : "PROPOSED";
}

/**
 * A person already decided this finding: the decision buttons are not offered again. A finding C2Pro accepted
 * automatically is NOT decided: the buyer can still "Confirmar" it or mark it "No procede" (ADR-034 Enmienda 1).
 */
export function isDecided(finding: PilotFinding): boolean {
  const status = rowStatus(finding);
  return status === "CONFIRMED" || status === "DISMISSED";
}

export interface RegisterFilters {
  severities: readonly Gravedad[];
  type: FindingType | "all";
  /** EPC control id, or "all". */
  control: string | "all";
  status: RowStatus | "all";
  onlyDecision: boolean;
  query: string;
}

export const NO_FILTERS: RegisterFilters = {
  severities: [],
  type: "all",
  control: "all",
  status: "all",
  onlyDecision: false,
  query: "",
};

export function hasActiveFilters(filters: RegisterFilters): boolean {
  return filters.severities.length > 0 || filters.type !== "all" || filters.control !== "all" ||
    filters.status !== "all" || filters.onlyDecision || filters.query.trim() !== "";
}

function fold(value: string): string {
  return value.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();
}

function matchesQuery(finding: PilotFinding, query: string): boolean {
  const needle = fold(query.trim());
  if (!needle) return true;
  const haystack = fold([
    finding.title,
    finding.summary,
    finding.description,
    finding.ask ?? "",
    finding.controlId ?? "",
    finding.controlId ? controlName(finding.controlId) : "",
    finding.type ? FINDING_TYPE_LABEL[finding.type] : "",
    ...finding.quotes.map((quote) => quote.text),
  ].join(" "));
  return needle.split(/\s+/).every((word) => haystack.includes(word));
}

/** `skip` leaves one dimension out, so the chips can show what each severity WOULD return. */
export function applyFilters(
  findings: readonly PilotFinding[],
  filters: RegisterFilters,
  skip?: "severities",
): PilotFinding[] {
  return findings.filter((finding) =>
    (skip === "severities" || filters.severities.length === 0 ||
      (finding.severity !== null && filters.severities.includes(finding.severity))) &&
    (filters.type === "all" || finding.type === filters.type) &&
    (filters.control === "all" || finding.controlId === filters.control) &&
    (filters.status === "all" || rowStatus(finding) === filters.status) &&
    (!filters.onlyDecision || rowStatus(finding) === "NEEDS_DECISION") &&
    matchesQuery(finding, filters.query));
}

export function severityChipCounts(
  findings: readonly PilotFinding[],
  filters: RegisterFilters,
): Record<Gravedad, number> {
  const counts = Object.fromEntries(GRAVEDADES.map((severity) => [severity, 0])) as Record<Gravedad, number>;
  for (const finding of applyFilters(findings, filters, "severities")) {
    if (finding.severity) counts[finding.severity] += 1;
  }
  return counts;
}

export type SortKey = "severity" | "type" | "control" | "title" | "page" | "status";
export type SortDirection = "asc" | "desc";

export const DEFAULT_SORT: { key: SortKey; direction: SortDirection } = { key: "severity", direction: "desc" };

export function firstPage(finding: PilotFinding): number | null {
  return finding.quotes.find((quote) => quote.page !== null)?.page ?? null;
}

const STATUS_ORDER: Record<RowStatus, number> = { NEEDS_DECISION: 0, PROPOSED: 1, AUTO_ACCEPTED: 2, CONFIRMED: 3, DISMISSED: 4 };

export interface DecisionCounts {
  confirmedHuman: number;
  acceptedAuto: number;
  dismissed: number;
  pendingDecision: number;
}

/** "X confirmados por ti · Y aceptados por C2Pro · Z no proceden · N pendientes de tu decisión". */
export function decisionCountsLine(counts: DecisionCounts): string {
  return `${counts.confirmedHuman} confirmados por ti · ${counts.acceptedAuto} aceptados por C2Pro · ` +
    `${counts.dismissed} no proceden · ${counts.pendingDecision} pendientes de tu decisión`;
}

/** Derived from the rows when the server did not publish `selective_reviews[].counts`. */
export function countDecisions(findings: readonly PilotFinding[]): DecisionCounts {
  const counts: DecisionCounts = { confirmedHuman: 0, acceptedAuto: 0, dismissed: 0, pendingDecision: 0 };
  for (const finding of findings) {
    const status = rowStatus(finding);
    if (status === "CONFIRMED") counts.confirmedHuman += 1;
    else if (status === "AUTO_ACCEPTED") counts.acceptedAuto += 1;
    else if (status === "DISMISSED") counts.dismissed += 1;
    else if (status === "NEEDS_DECISION") counts.pendingDecision += 1;
  }
  return counts;
}

function compareBy(key: SortKey, a: PilotFinding, b: PilotFinding): number {
  switch (key) {
    case "severity": return severityRank(a.severity) - severityRank(b.severity);
    case "type": return (a.type ?? "").localeCompare(b.type ?? "");
    case "control": return (a.controlId ?? "ZZZ").localeCompare(b.controlId ?? "ZZZ");
    case "title": return a.title.localeCompare(b.title, "es");
    case "page": return (firstPage(a) ?? Number.MAX_SAFE_INTEGER) - (firstPage(b) ?? Number.MAX_SAFE_INTEGER);
    case "status": return STATUS_ORDER[rowStatus(a)] - STATUS_ORDER[rowStatus(b)];
  }
}

/**
 * Default: severity (worst first), then EPC control, then the model's own order. `gatedFirst` puts the findings that
 * wait for the buyer's decision before the rest (Revisión). Any other column sorts by itself, ties by the default.
 */
export function sortRows(
  findings: readonly PilotFinding[],
  sort: { key: SortKey; direction: SortDirection } = DEFAULT_SORT,
  options: { gatedFirst?: boolean } = {},
): PilotFinding[] {
  const sign = sort.direction === "asc" ? 1 : -1;
  return [...findings].sort((a, b) => {
    if (options.gatedFirst) {
      const gated = Number(rowStatus(b) === "NEEDS_DECISION") - Number(rowStatus(a) === "NEEDS_DECISION");
      if (gated !== 0) return gated;
    }
    if (sort.key === "severity" && sort.direction === "desc") return compareFindings(a, b);
    return sign * compareBy(sort.key, a, b) || compareFindings(a, b);
  });
}
