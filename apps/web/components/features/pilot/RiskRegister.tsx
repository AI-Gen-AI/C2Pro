"use client";

/**
 * The risk register: the filterable table a buyer knows from Excel. ONE component for Resumen (top 5), Alertas (all) and
 * Revisión (tabs). Quotes (literal contract text) are never mixed with the AI explanation: each lives in its own panel.
 */
import Link from "next/link";
import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EPC_CONTROLS, controlName } from "@/lib/pilot-review/epc-controls";
import { evidenceHref } from "@/lib/pilot-review/evidence-link";
import {
  FINDING_TYPE_LABEL,
  GRAVEDADES,
  GRAVEDAD_LABEL,
  type FindingType,
  type Gravedad,
  type PilotFinding,
} from "@/lib/pilot-review/findings";
import {
  DEFAULT_SORT,
  NO_FILTERS,
  ROW_STATUSES,
  ROW_STATUS_LABEL,
  applyFilters,
  firstPage,
  hasActiveFilters,
  isDecided,
  rowStatus,
  severityChipCounts,
  sortRows,
  type RegisterFilters,
  type RowStatus,
  type SortDirection,
  type SortKey,
} from "@/lib/pilot-review/risk-register";
import { REASON_REQUIRED_MESSAGE, type FindingDecision } from "@/lib/pilot-review/use-finding-decision";
import { FindingQuote } from "./FindingSourceLine";
import { gravedadClass } from "./pilot-ui";

const TYPES: readonly FindingType[] = ["RIESGO", "INCOHERENCIA", "AUSENCIA"];

const STATUS_VARIANT: Record<RowStatus, "outline" | "warning" | "success" | "secondary"> = {
  NEEDS_DECISION: "warning",
  PROPOSED: "outline",
  AUTO_ACCEPTED: "secondary",
  CONFIRMED: "success",
  DISMISSED: "secondary",
};

const COLUMNS: Array<{ key: SortKey; label: string }> = [
  { key: "severity", label: "Gravedad" },
  { key: "type", label: "Tipo" },
  { key: "control", label: "Control EPC" },
  { key: "title", label: "Riesgo" },
  { key: "page", label: "Pág." },
  { key: "status", label: "Estado" },
];

type Panel = "ask" | "quotes" | "explain";

export interface RiskRegisterProps {
  projectId: string;
  findings: readonly PilotFinding[];
  /** Document the findings belong to; a finding's own `documentId` wins. */
  documentId: string | null;
  /** "top": a plain table with no filter bar (Resumen). "full": filters, counts and sortable columns. */
  variant?: "full" | "top";
  /** Findings that wait for the buyer's decision come first (Revisión). */
  gatedFirst?: boolean;
  /** The "Controles EPC" facet owns the control filter when these two are given. */
  controlFilter?: string | null;
  onControlFilterChange?: (controlId: string | null) => void;
  /** Present for B1 runs: Confirmar / No procede on every row. Absent: no decision buttons. */
  onDecide?: (finding: PilotFinding, action: FindingDecision, reason: string) => Promise<void>;
  /** Partial (unsaved) results: no decisions, no "requires your decision" state, and no deep links to the PDF. */
  readOnly?: boolean;
  emptyMessage?: string;
  testId?: string;
}

function Row({
  projectId,
  finding,
  documentId,
  onDecide,
  readOnly = false,
}: Readonly<{
  projectId: string;
  finding: PilotFinding;
  documentId: string | null;
  onDecide?: RiskRegisterProps["onDecide"];
  readOnly?: boolean;
}>) {
  const [open, setOpen] = useState<Record<Panel, boolean>>({ ask: false, quotes: false, explain: false });
  const [dismissing, setDismissing] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState<FindingDecision | null>(null);
  const [error, setError] = useState<string | null>(null);

  const status: RowStatus = readOnly ? "PROPOSED" : rowStatus(finding);
  const page = firstPage(finding);
  const first = finding.quotes[0];
  // Partial results are not persisted: there is no finding to resolve a quote against, so no PDF deep links.
  const docId = readOnly ? null : (finding.documentId ?? documentId);
  const toggle = (panel: Panel) => setOpen((current) => ({ ...current, [panel]: !current[panel] }));
  const anyOpen = open.ask || open.quotes || open.explain;

  const run = async (action: FindingDecision) => {
    if (!onDecide) return;
    if (action === "DISMISSED" && !reason.trim()) {
      setError(REASON_REQUIRED_MESSAGE);
      return;
    }
    setBusy(action);
    setError(null);
    try {
      await onDecide(finding, action, reason);
      setDismissing(false);
      setReason("");
    } catch {
      setError("No se pudo registrar la decisión. Inténtalo de nuevo.");
    } finally {
      setBusy(null);
    }
  };

  const toggleButton = (panel: Panel, label: string, disabled = false) => (
    <Button
      type="button"
      size="sm"
      variant="outline"
      className="h-7 px-2 text-xs"
      aria-expanded={open[panel]}
      aria-label={`${label}: ${finding.title}`}
      disabled={disabled}
      onClick={() => toggle(panel)}
      data-testid={`risk-toggle-${panel}-${finding.id}`}
    >
      {label} {open[panel] ? <ChevronDown className="ml-1 h-3 w-3" aria-hidden /> : <ChevronRight className="ml-1 h-3 w-3" aria-hidden />}
    </Button>
  );

  return (
    <>
      <tr className="border-b align-top" data-testid={`risk-row-${finding.id}`} data-status={status}>
        <td className="px-2 py-2">
          <Badge variant="outline" className={gravedadClass(finding.severity)}>
            {finding.severity ? GRAVEDAD_LABEL[finding.severity] : "Sin evaluar"}
          </Badge>
        </td>
        <td className="px-2 py-2 text-sm">{finding.type ? FINDING_TYPE_LABEL[finding.type] : "—"}</td>
        <td className="px-2 py-2 text-sm">
          {finding.controlId ? (
            <span title={controlName(finding.controlId)}>
              <span className="font-mono text-xs">{finding.controlId}</span>
              <span className="block text-xs text-muted-foreground">{controlName(finding.controlId)}</span>
            </span>
          ) : "—"}
        </td>
        <td className="min-w-[14rem] px-2 py-2">
          <button
            type="button"
            className="line-clamp-1 w-full text-left text-sm font-medium hover:underline"
            aria-expanded={open.explain}
            onClick={() => toggle("explain")}
            data-testid={`risk-title-${finding.id}`}
          >
            {finding.title}
          </button>
        </td>
        <td className="px-2 py-2 text-sm tabular-nums">
          {page ?? "—"}
          {page !== null && first && !first.pageConfirmed ? <span className="block text-xs text-muted-foreground">por confirmar</span> : null}
        </td>
        <td className="px-2 py-2">
          <Badge variant={STATUS_VARIANT[status]} className="whitespace-normal" data-testid={`risk-status-${finding.id}`}>
            {ROW_STATUS_LABEL[status]}
          </Badge>
          {status === "AUTO_ACCEPTED" ? (
            <span className="mt-1 block text-xs text-muted-foreground" data-testid={`risk-auto-hint-${finding.id}`}>
              Sin revisión humana. Confírmalo o márcalo «No procede».
            </span>
          ) : null}
        </td>
        <td className="px-2 py-2">
          <div className="flex flex-wrap gap-1">
            {toggleButton("ask", "Qué pedir", !finding.ask)}
            {toggleButton("quotes", "Cita", finding.quotes.length === 0)}
            {docId ? (
              <Link
                className="inline-flex h-7 items-center rounded-md border px-2 text-xs font-medium text-primary hover:bg-muted"
                aria-label={`Ver en el PDF: ${finding.title}`}
                href={evidenceHref({ projectId, documentId: docId, page: first?.page ?? null, findingId: finding.id, quoteIndex: 0, revisionId: finding.revisionId })}
              >
                Ver en el PDF
              </Link>
            ) : null}
            {onDecide && !isDecided(finding) ? (
              <>
                <Button type="button" size="sm" className="h-7 px-2 text-xs" disabled={busy !== null}
                  aria-label={`Confirmar: ${finding.title}`} onClick={() => void run("CONFIRMED")}
                  data-testid={`risk-confirm-${finding.id}`}>
                  {busy === "CONFIRMED" ? "Registrando…" : "Confirmar"}
                </Button>
                <Button type="button" size="sm" variant="outline" className="h-7 px-2 text-xs" disabled={busy !== null}
                  aria-label={`No procede: ${finding.title}`} aria-expanded={dismissing}
                  onClick={() => setDismissing((current) => !current)} data-testid={`risk-dismiss-${finding.id}`}>
                  No procede
                </Button>
              </>
            ) : null}
          </div>
        </td>
      </tr>
      {anyOpen || dismissing || error ? (
        <tr className="border-b bg-muted/20" data-testid={`risk-detail-${finding.id}`}>
          <td colSpan={7} className="space-y-3 px-4 py-3 text-sm">
            {open.ask && finding.ask ? (
              <section aria-label="Qué pedir" data-testid={`risk-ask-${finding.id}`}>
                <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Qué pedir en la negociación</h4>
                <p>{finding.ask}</p>
              </section>
            ) : null}
            {open.quotes ? (
              <section aria-label="Cita del contrato" data-testid={`risk-quotes-${finding.id}`} className="space-y-2">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Cita literal del contrato</h4>
                {finding.quotes.map((quote, index) => (
                  <FindingQuote key={`${finding.id}-${index}`} projectId={projectId} documentId={docId}
                    findingId={finding.id} quoteIndex={index} quote={quote} revisionId={finding.revisionId}
                    testId={`risk-quote-${finding.id}-${index}`} />
                ))}
              </section>
            ) : null}
            {open.explain ? (
              <section aria-label="Análisis de la IA" data-testid={`risk-explain-${finding.id}`}>
                <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Análisis de la IA · no es una cita del contrato</h4>
                <p className="whitespace-pre-line">{finding.description || finding.summary || "La IA no ha aportado más explicación."}</p>
              </section>
            ) : null}
            {dismissing && onDecide ? (
              <div className="space-y-2" data-testid={`risk-dismiss-form-${finding.id}`}>
                <label className="block text-xs font-medium" htmlFor={`risk-reason-${finding.id}`}>
                  Motivo (obligatorio) para «No procede»
                </label>
                <textarea id={`risk-reason-${finding.id}`} className="block w-full rounded-md border bg-background p-2 text-sm"
                  rows={2} value={reason} onChange={(event) => setReason(event.target.value)} />
                <div className="flex gap-2">
                  <Button type="button" size="sm" disabled={busy !== null} onClick={() => void run("DISMISSED")}
                    data-testid={`risk-dismiss-submit-${finding.id}`}>
                    {busy === "DISMISSED" ? "Registrando…" : "Registrar «No procede»"}
                  </Button>
                  <Button type="button" size="sm" variant="ghost" onClick={() => { setDismissing(false); setError(null); }}>
                    Cancelar
                  </Button>
                </div>
              </div>
            ) : null}
            {error ? <p role="alert" className="text-sm text-destructive" data-testid={`risk-error-${finding.id}`}>{error}</p> : null}
          </td>
        </tr>
      ) : null}
    </>
  );
}

export function RiskRegister({
  projectId,
  findings,
  documentId,
  variant = "full",
  gatedFirst = false,
  readOnly = false,
  controlFilter,
  onControlFilterChange,
  onDecide,
  emptyMessage = "No hay hallazgos que mostrar.",
  testId = "risk-register",
}: Readonly<RiskRegisterProps>) {
  const [filters, setFilters] = useState<RegisterFilters>(NO_FILTERS);
  const [sort, setSort] = useState<{ key: SortKey; direction: SortDirection }>(DEFAULT_SORT);
  const controlled = onControlFilterChange !== undefined;
  const effective: RegisterFilters = controlled ? { ...filters, control: controlFilter ?? "all" } : filters;
  const patch = (next: Partial<RegisterFilters>) => {
    if (controlled && "control" in next) onControlFilterChange(next.control === "all" || !next.control ? null : next.control);
    setFilters((current) => ({ ...current, ...next }));
  };

  const full = variant === "full";
  const visible = useMemo(
    () => sortRows(full ? applyFilters(findings, effective) : findings, sort, { gatedFirst }),
    [findings, effective, sort, gatedFirst, full],
  );
  const chipCounts = useMemo(() => severityChipCounts(findings, effective), [findings, effective]);

  const toggleSort = (key: SortKey) =>
    setSort((current) => current.key === key
      ? { key, direction: current.direction === "asc" ? "desc" : "asc" }
      : { key, direction: key === "severity" ? "desc" : "asc" });

  return (
    <div className="space-y-3" data-testid={testId}>
      {full ? (
        <div className="space-y-2 rounded-lg border bg-card p-3" data-testid={`${testId}-filters`}>
          <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filtrar por gravedad">
            {GRAVEDADES.map((gravedad: Gravedad) => {
              const active = effective.severities.includes(gravedad);
              return (
                <button key={gravedad} type="button" aria-pressed={active}
                  className={`rounded-full border px-3 py-1 text-xs font-medium ${active ? "border-primary bg-primary/10 text-primary" : "bg-background"}`}
                  onClick={() => patch({
                    severities: active
                      ? effective.severities.filter((value) => value !== gravedad)
                      : [...effective.severities, gravedad],
                  })}
                  data-testid={`risk-chip-${gravedad}`}>
                  {GRAVEDAD_LABEL[gravedad]} ({chipCounts[gravedad]})
                </button>
              );
            })}
          </div>
          <div className="flex flex-wrap items-end gap-3">
            <label className="text-xs">
              <span className="mb-1 block font-medium">Tipo</span>
              <select className="rounded-md border bg-background px-2 py-1 text-sm" value={effective.type}
                onChange={(event) => patch({ type: event.target.value as FindingType | "all" })}>
                <option value="all">Todos</option>
                {TYPES.map((type) => <option key={type} value={type}>{FINDING_TYPE_LABEL[type]}</option>)}
              </select>
            </label>
            <label className="text-xs">
              <span className="mb-1 block font-medium">Control EPC</span>
              <select className="max-w-[16rem] rounded-md border bg-background px-2 py-1 text-sm" value={effective.control}
                onChange={(event) => patch({ control: event.target.value })}>
                <option value="all">Todos</option>
                {EPC_CONTROLS.map((control) => <option key={control.id} value={control.id}>{control.id} · {control.name}</option>)}
              </select>
            </label>
            {readOnly ? null : (<>
            <label className="text-xs">
              <span className="mb-1 block font-medium">Estado</span>
              <select className="rounded-md border bg-background px-2 py-1 text-sm" value={effective.status}
                onChange={(event) => patch({ status: event.target.value as RowStatus | "all" })}>
                <option value="all">Todos</option>
                {ROW_STATUSES.map((status) => <option key={status} value={status}>{ROW_STATUS_LABEL[status]}</option>)}
              </select>
            </label>
            <label className="flex items-center gap-2 pb-1 text-sm">
              <input type="checkbox" checked={effective.onlyDecision}
                onChange={(event) => patch({ onlyDecision: event.target.checked })} />
              Solo lo que requiere decisión
            </label>
            </>)}
            <label className="min-w-[12rem] flex-1 text-xs">
              <span className="mb-1 block font-medium">Buscar</span>
              <input type="search" className="w-full rounded-md border bg-background px-2 py-1 text-sm"
                placeholder="Buscar en los hallazgos" value={effective.query}
                onChange={(event) => patch({ query: event.target.value })} />
            </label>
          </div>
          <p className="flex items-center gap-3 text-xs text-muted-foreground" role="status" data-testid={`${testId}-count`}>
            Mostrando {visible.length} de {findings.length}
            {hasActiveFilters(effective) ? (
              <button type="button" className="font-medium text-primary underline-offset-4 hover:underline"
                onClick={() => { setFilters(NO_FILTERS); if (controlled) onControlFilterChange(null); }}>
                Limpiar filtros
              </button>
            ) : null}
          </p>
        </div>
      ) : null}

      {visible.length === 0 ? (
        <p className="rounded-md border bg-muted/40 p-3 text-sm" role="status" data-testid={`${testId}-empty`}>
          {findings.length === 0 ? emptyMessage : "Ningún hallazgo coincide con los filtros."}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border bg-card">
          <table className="w-full text-left" data-testid={`${testId}-table`}>
            <caption className="sr-only">Registro de riesgos del contrato</caption>
            <thead>
              <tr className="border-b bg-muted/40 text-xs text-muted-foreground">
                {COLUMNS.map((column) => (
                  <th key={column.key} scope="col" className="px-2 py-2 font-medium"
                    aria-sort={sort.key === column.key ? (sort.direction === "asc" ? "ascending" : "descending") : "none"}>
                    {full ? (
                      <button type="button" className="inline-flex items-center gap-1 hover:text-foreground"
                        onClick={() => toggleSort(column.key)} data-testid={`risk-sort-${column.key}`}>
                        {column.label}
                        {sort.key === column.key ? <span aria-hidden>{sort.direction === "asc" ? "▲" : "▼"}</span> : null}
                      </button>
                    ) : column.label}
                  </th>
                ))}
                <th scope="col" className="px-2 py-2 font-medium">Acciones</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((finding) => (
                <Row key={finding.id} projectId={projectId} finding={finding} documentId={documentId} onDecide={onDecide}
                  readOnly={readOnly} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
