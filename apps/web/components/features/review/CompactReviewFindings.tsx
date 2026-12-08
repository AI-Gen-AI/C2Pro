"use client";

import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { ReviewFindingResponse } from "@/lib/api/generated/models";
import type { FindingDecisionAction } from "@/lib/api/generated/models/findingDecisionAction";
import { FindingEvidenceBadge } from "./FindingEvidenceBadge";
import { findingSeverity, proposedSeverityPresentation, REVIEW_COPY } from "./review-copy";

const PAGE_SIZE = 25;
const ALL = "ALL";

type SeverityPresentation = { value: string; label: string };
type Decision = FindingDecisionAction | "PENDING" | "CONFIRMATION_INVALID";

/**
 * Proposed severity is explicitly attributed to AI and never shown as validated.
 * A server status other than PROPOSED_UNVALIDATED withholds the proposal. A document impact level is never used.
 */
export function findingSeverityPresentation(risk: Record<string, unknown>): SeverityPresentation {
  const status = risk.severity_status;
  const withheld = status != null && status !== "PROPOSED_UNVALIDATED";
  const proposed = proposedSeverityPresentation(withheld ? null : risk.severity_proposed);
  if (proposed.proposed) return { value: proposed.value, label: proposed.label };
  const legacy = findingSeverity(risk.severity);
  if (legacy && risk.severity_proposed == null && status == null) return { value: legacy, label: `Severidad informada: ${legacy}` };
  return { value: proposed.value, label: proposed.label };
}

export type CompactFindingRow = {
  finding: ReviewFindingResponse;
  title: string;
  area: string;
  severity: SeverityPresentation;
  decision: Decision;
  decisionLabel: string;
  exact: boolean;
};

const DECISIONS: { key: Decision; label: string }[] = [
  { key: "PENDING", label: REVIEW_COPY.undecided },
  { key: "CONFIRMED", label: REVIEW_COPY.actions.CONFIRMED.state },
  { key: "DISMISSED", label: REVIEW_COPY.actions.DISMISSED.state },
  { key: "NEEDS_INFO", label: REVIEW_COPY.actions.NEEDS_INFO.state },
  { key: "CORRECTION_PROPOSED", label: REVIEW_COPY.actions.CORRECTION_PROPOSED.state },
  { key: "CONFIRMATION_INVALID", label: "Confirmación con evidencia incompleta" },
];

export function CompactReviewFindings({
  rows,
  renderDetail,
  areaLabel = "Área",
}: Readonly<{
  rows: readonly CompactFindingRow[];
  renderDetail: (finding: ReviewFindingResponse) => ReactNode;
  /** What the grouping column is called: "Área" for legacy findings, "Control" for global-review ones. */
  areaLabel?: string;
}>) {
  const [severity, setSeverity] = useState(ALL);
  const [area, setArea] = useState(ALL);
  const [decision, setDecision] = useState(ALL);
  const [page, setPage] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  const requestedFocus = useRef<string | null>(null);

  const filtered = rows.filter((row) =>
    (severity === ALL || row.severity.value === severity) &&
    (area === ALL || row.area === area) &&
    (decision === ALL || row.decision === decision));
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const activePage = Math.min(page, pageCount - 1);
  const visible = filtered.slice(activePage * PAGE_SIZE, (activePage + 1) * PAGE_SIZE);
  const decided = rows.filter((row) => row.decision !== "PENDING").length;
  const pending = rows.length - decided;

  useEffect(() => {
    const id = requestedFocus.current;
    if (!id) return;
    const button = buttons.current.get(id);
    if (button) {
      requestedFocus.current = null;
      button.focus();
    }
  }, [selectedId, activePage, severity, area, decision]);

  function resetPage() {
    setPage(0);
    setSelectedId(null);
    requestedFocus.current = null;
  }

  function select(index: number, source: readonly CompactFindingRow[], focus = true) {
    const row = source[index];
    if (!row) return;
    const id = row.finding.finding_id;
    setPage(Math.floor(index / PAGE_SIZE));
    setSelectedId(id);
    if (focus) {
      requestedFocus.current = id;
      // Focus immediately for a visible row, and again after any filter/page change.
      buttons.current.get(id)?.focus();
    }
  }

  function onRowKey(event: KeyboardEvent<HTMLButtonElement>, row: CompactFindingRow) {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    let delta = 0;
    if (event.key === "ArrowDown" || event.key === "j") delta = 1;
    if (event.key === "ArrowUp" || event.key === "k") delta = -1;
    if (!delta) return;
    event.preventDefault();
    const index = filtered.findIndex((entry) => entry.finding.finding_id === row.finding.finding_id);
    const next = index + delta;
    if (index >= 0 && next >= 0 && next < filtered.length) select(next, filtered);
  }

  function nextPending() {
    if (!pending) return;
    // Search the entire review, not only the active filter/page. Start after selection, then wrap.
    const from = rows.findIndex((row) => row.finding.finding_id === selectedId);
    for (let step = 1; step <= rows.length; step++) {
      const index = (from + step) % rows.length;
      const row = rows[index];
      if (row.decision !== "PENDING") continue;
      const visibleIndex = filtered.findIndex((entry) => entry.finding.finding_id === row.finding.finding_id);
      if (visibleIndex >= 0) select(visibleIndex, filtered);
      else {
        setSeverity(ALL);
        setArea(ALL);
        setDecision(ALL);
        select(index, rows);
      }
      return;
    }
  }

  const severities = [...new Set(rows.map((row) => row.severity.value))];
  const areas = [...new Set(rows.map((row) => row.area))].sort((a, b) => a.localeCompare(b));
  const selectClass = "block w-full rounded border bg-background p-2 text-sm";

  return (
    <div className="mt-3 space-y-3" data-testid="compact-findings">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <output data-testid="compact-findings-progress" className="font-medium">
          {decided} de {rows.length} decididos · {pending} sin decisión
        </output>
        <Button type="button" size="sm" onClick={nextPending} disabled={pending === 0}>
          Siguiente pendiente
        </Button>
      </div>
      <div className="grid gap-2 sm:grid-cols-3">
        <label className="text-xs font-medium">
          <span>Severidad</span>
          <select aria-label="Filtrar por severidad" className={selectClass} value={severity}
            onChange={(event) => { setSeverity(event.target.value); resetPage(); }}>
            <option value={ALL}>Todas</option>
            {severities.map((value) => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
        <label className="text-xs font-medium">
          <span>{areaLabel}</span>
          <select aria-label={`Filtrar por ${areaLabel.toLowerCase()}`} className={selectClass} value={area}
            onChange={(event) => { setArea(event.target.value); resetPage(); }}>
            <option value={ALL}>Todas</option>
            {areas.map((value) => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
        <label className="text-xs font-medium">
          <span>Decisión</span>
          <select aria-label="Filtrar por decisión" className={selectClass} value={decision}
            onChange={(event) => { setDecision(event.target.value); resetPage(); }}>
            <option value={ALL}>Todas</option>
            {DECISIONS.map((entry) => <option key={entry.key} value={entry.key}>{entry.label}</option>)}
          </select>
        </label>
      </div>
      <output className="block text-xs text-muted-foreground">
        {filtered.length} de {rows.length} hallazgos coinciden con los filtros. Usa las flechas o j/k para navegar.
      </output>
      {filtered.length === 0 ? <p>No hay hallazgos con estos filtros.</p> : null}
      <ul className="space-y-1" aria-label="Lista compacta de hallazgos">
        {visible.map((row) => {
          const { finding } = row;
          const id = finding.finding_id;
          const expanded = selectedId === id;
          return (
            <li key={id} className="rounded border bg-background" data-testid={`compact-finding-${finding.ordinal}`}>
              <div className="flex flex-wrap items-center gap-2 px-2 py-1">
                <button type="button"
                  ref={(node) => { if (node) buttons.current.set(id, node); else buttons.current.delete(id); }}
                  className="min-w-0 flex-1 space-y-1 rounded p-1 text-left focus-visible:outline focus-visible:outline-2"
                  aria-expanded={expanded}
                  data-testid={`compact-open-${finding.ordinal}`}
                  onKeyDown={(event) => onRowKey(event, row)}
                  onClick={() => setSelectedId(expanded ? null : id)}>
                  <span className="block break-words font-medium">{row.title}</span>
                  <span className="flex flex-wrap gap-2 text-xs">
                    <span>{row.area}</span>
                    <span>{row.severity.label}</span>
                    <Badge variant="outline">{row.decisionLabel}</Badge>
                  </span>
                </button>
                <FindingEvidenceBadge exact={row.exact}
                  testId={`compact-evidence-${finding.ordinal}`}
                  pdfStatus={finding.risk.original_pdf_quote_status}
                  pageStatus={finding.risk.page_verification_status}
                  page={finding.risk.page_number}
                  locator={finding.risk.source_locator} />
              </div>
              {expanded ? (
                <ul className="border-t p-2" data-testid="compact-expanded-detail">
                  {renderDetail(finding)}
                </ul>
              ) : null}
            </li>
          );
        })}
      </ul>
      <nav aria-label="Páginas de hallazgos" className="flex flex-wrap items-center justify-between gap-2">
        <Button type="button" variant="outline" size="sm" disabled={activePage === 0}
          onClick={() => { setPage(activePage - 1); setSelectedId(null); }}>Anterior</Button>
        <span className="text-xs">Página {activePage + 1} de {pageCount}</span>
        <Button type="button" variant="outline" size="sm" disabled={activePage === pageCount - 1}
          onClick={() => { setPage(activePage + 1); setSelectedId(null); }}>Siguiente página</Button>
      </nav>
    </div>
  );
}
