"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { apiClient } from "@/lib/api/client";
import { FindingEvidenceBadge } from "@/components/features/review/FindingEvidenceBadge";
import { REVIEW_COPY, optionalReviewText, proposedSeverityPresentation } from "@/components/features/review/review-copy";

/** A21: read-only N4 proposal. This endpoint is NOT the authorized HITL decision ledger. */
type Finding = {
  finding_key: string;
  window_ordinal: number;
  title: string;
  interpretation: string;
  clause_ref: string | null;
  source_quote: string | null;
  n2_quote_status: string;
  original_pdf_quote_status?: string | null;
  /** #1339: PAGE_LOCATED only for a source-bound physical page; otherwise PAGE_UNRESOLVED. */
  page_status?: string | null;
  /** Validated severity: always UNASSESSED in this read-only proposal view. */
  severity: string;
  /** AI proposal from the persisted N4 claim; only meaningful with PROPOSED_UNVALIDATED. */
  severity_proposed?: string | null;
  severity_status?: string | null;
  review_state: string;
  dimension?: string | null;
  category?: string | null;
  page_start?: number | null;
  page_end?: number | null;
  consequences?: string | null;
  consequence?: string | null;
};
type WindowInfo = {
  ordinal: number;
  status: string;
  blocked_reason: string | null;
  blocked_detail?: string | null;
  unresolved_refs: string[];
  has_result: boolean;
};
type ModelAttempt = {
  window_ordinal: number;
  reserved_model: string;
  observed_model: string | null;
  observed_provider: string | null;
  receipt_status: string;
};
type N4Result = {
  status: string;
  run_id?: string;
  document_revision_id?: string;
  model_attempts?: ModelAttempt[];
  total_findings: number | null;
  findings: Finding[];
  coverage: {
    total: number;
    windows_with_result: number;
    examined: number;
    blocked: number;
    windows: WindowInfo[];
  } | null;
};

// A22: report counts only for a server-pinned revision/run with a consistent window inventory.
function checkedCoverage(data: N4Result | null): N4Result["coverage"] {
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const c = data?.coverage;
  if (!c || !uuid.test(data?.run_id ?? "") || !uuid.test(data?.document_revision_id ?? "") ||
    !Number.isSafeInteger(c.total) || c.total <= 0 || !Array.isArray(c.windows) ||
    c.windows.length !== c.total) return null;
  const ordinals = new Set<number>();
  for (const w of c.windows) {
    if (!w || !Number.isSafeInteger(w.ordinal) || w.ordinal < 0 || w.ordinal >= c.total ||
      ordinals.has(w.ordinal) || !["PENDING", "CLAIMED", "FAILED", "BLOCKED", "EXAMINED"].includes(w.status) ||
      typeof w.has_result !== "boolean" || !Array.isArray(w.unresolved_refs) ||
      (w.status === "EXAMINED" && !w.has_result)) return null;
    ordinals.add(w.ordinal);
  }
  return c.examined === c.windows.filter(w => w.status === "EXAMINED").length &&
    c.blocked === c.windows.filter(w => w.status === "BLOCKED").length &&
    c.windows_with_result === c.windows.filter(w => w.has_result).length ? c : null;
}

const AREA_LABELS: Record<string, string> = {
  TIME: "Schedule",
  SCHEDULE: "Schedule",
  BUDGET: "Budget",
  COST: "Budget",
  SCOPE: "Scope",
  QUALITY: "Quality",
  LEGAL: "Contract conditions",
  CONTRACTUAL: "Contract conditions",
  SUPPLY_CHAIN: "Supply chain",
  PROCUREMENT: "Supply chain",
};

function businessArea(finding: Finding): string {
  const key = (finding.dimension || finding.category || "").trim().toUpperCase();
  return AREA_LABELS[key] ?? "Area not evaluated";
}

function brief(text: string | null | undefined): string {
  if (!text) return "The business impact has not been evaluated.";
  const normalized = text.replace(/\s+/g, " ").trim();
  if (normalized.length <= 190) return normalized;
  const stop = normalized.slice(0, 190).lastIndexOf(" ");
  return normalized.slice(0, Math.max(100, stop)).trimEnd() + "…";
}

function groupByBusinessArea(findings: Finding[]): Array<[string, Finding[]]> {
  const grouped = new Map<string, Finding[]>();
  for (const finding of findings) {
    const area = businessArea(finding);
    grouped.set(area, [...(grouped.get(area) ?? []), finding]);
  }
  return [...grouped.entries()].sort(([left], [right]) => left.localeCompare(right));
}

export default function N4FindingsPage() {
  const { id: projectId, documentId } = useParams<{ id: string; documentId: string }>();
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<N4Result | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(false);
    setData(null);
    apiClient.get<N4Result>(
      "/projects/" + projectId + "/documents/" + documentId + "/n4-findings",
      { params: { offset, limit: 100 } },
    ).then((response) => { if (active) setData(response.data); })
      .catch(() => { if (active) { setData(null); setError(true); } })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [projectId, documentId, offset]);

  const coverage = checkedCoverage(data);
  const gaps = coverage?.windows.filter((window) =>
    window.status !== "EXAMINED" || !window.has_result ||
    Boolean(window.blocked_reason || window.unresolved_refs.length > 0),
  ) ?? [];

  return (
    <main className="mx-auto max-w-5xl space-y-6 p-6" data-testid="n4-findings-view">
      <Link href={"/projects/" + projectId + "/documents"} className="text-sm underline">
        Back to documents
      </Link>
      <h1 className="text-2xl font-semibold">Contract findings requiring review</h1>
      <p className="text-sm text-muted-foreground">
        These are unapproved AI proposals, not confirmed contractual risks.
        A quotation found in extracted text does not verify the original PDF, its page, or the interpretation.
        Individual decisions must be made through the authorized review workflow.
      </p>

      {loading ? (
        <p role="status">Loading provisional findings…</p>
      ) : error ? (
        <p role="alert">Findings unavailable or document revision superseded. Access may also be restricted.</p>
      ) : data?.status === "RESULTS_NOT_AVAILABLE" ? (
        <p data-testid="n4-not-run">
          No analysis results are available. This does not mean zero risks; the document remains not evaluated.
        </p>
      ) : data ? (
        <>
          <section className="space-y-3 rounded-xl border p-4" data-testid="n4-coverage" aria-label="Cobertura del análisis y secciones que faltan">
            <Badge variant="outline">Review required — analysis not validated</Badge>
            {coverage ? (
              <p data-testid="n4-coverage-counts">
                {coverage.examined} sections examined; {coverage.blocked} sections blocked;
                {" "}{coverage.total - coverage.examined} sections not AI-examined;
                {" "}{coverage.windows_with_result} of {coverage.total} sections with saved results.
              </p>
            ) : <p data-testid="n4-coverage-unknown">Coverage UNKNOWN: revision/run identity or window inventory unavailable or inconsistent.</p>}
            <p className="text-xs text-muted-foreground">
              Saved results do not prove complete contractual coverage. Missing or unassessed sections, including human waivers, are not AI-examined.
            </p>
            {data.model_attempts?.length ? (
              <details data-testid="n4-model-attempts" className="space-y-2 text-sm">
                <summary className="cursor-pointer font-medium">Model usage by section</summary>
                <p className="text-muted-foreground">El modelo utilizado se muestra según el registro de ejecución, no se deduce del modelo previsto.</p>
                <ul className="space-y-1">
                  {data.model_attempts.map((attempt, index) => (
                    <li key={attempt.window_ordinal + ":" + index}>
                      Section {attempt.window_ordinal + 1} — Reserved model: {attempt.reserved_model}.
                      {" "}Observed model: {attempt.observed_model ?? "Not reported"}.
                      {" "}Provider: {attempt.observed_provider ?? "Not reported"}.
                      {" "}Receipt: {attempt.receipt_status}.
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
            {gaps.length > 0 ? (
              <div className="space-y-2" role="status">
                <h2 className="font-medium">Sections requiring attention</h2>
                {gaps.map((window) => window.status === "BLOCKED" && window.blocked_reason === "HUMAN_WAIVED_GAP" ? (
                  <div key={window.ordinal} className="space-y-1" data-testid="n4-human-waiver-summary">
                    <p className="text-sm">Section {window.ordinal + 1}: Dispensada por una persona; no examinada por la IA.</p>
                    <p className="text-xs text-muted-foreground">Consulta la revisión autorizada para conocer motivo, responsable y fecha. No equivale a aprobar el contrato.</p>
                  </div>
                ) : (
                  <div key={window.ordinal} className="space-y-1">
                    <p className="text-sm break-words" data-testid="n4-unresolved">
                      Sección {window.ordinal + 1} de {data.coverage?.total}. Sección no analizada: {optionalReviewText(window.blocked_detail) ?? optionalReviewText(window.blocked_reason) ?? "Motivo no informado"}. Reintento pendiente del flujo autorizado.
                    </p>
                    {window.unresolved_refs.length > 0 ? (
                      <p className="text-xs text-muted-foreground" data-testid="n4-unresolved-refs">{window.unresolved_refs.join("; ")}</p>
                    ) : null}
                    <Button type="button" variant="outline" disabled aria-label={`Retry section ${window.ordinal + 1} of ${data.coverage?.total}`}>
                      Reintentar
                    </Button>
                  </div>
                ))}
              </div>
            ) : null}
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="outline" disabled aria-disabled="true">
                Retry failed sections
              </Button>
              <Button type="button" variant="outline" disabled aria-disabled="true">
                Close gap manually
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">
              These actions require a verified server workflow and reviewer authorization. They cannot be completed from this read-only view.
            </p>
          </section>

          <section className="space-y-4" aria-label="Hallazgos propuestos por área de negocio">
            <p role="note" className="text-xs text-muted-foreground" data-testid="finding-interpretation-warning">{REVIEW_COPY.warning}</p>
            <h2 className="text-lg font-medium">
              {data.total_findings ?? "Uncounted"} proposed findings
            </h2>
            {data.findings.length === 0 ? (
              <p>No findings on this page. The analysis has not certified zero risk.</p>
            ) : null}
            {groupByBusinessArea(data.findings).map(([area, findings]) => (
              <section key={area} className="space-y-3" aria-label={"Proposed findings: " + area}>
                <h3 className="text-base font-semibold">{area}</h3>
                <ul className="space-y-3">
                  {findings.map((finding) => {
                    const consequences = optionalReviewText(finding.consequences) ?? optionalReviewText(finding.consequence);
                    const severity = proposedSeverityPresentation(
                      finding.severity_status === "PROPOSED_UNVALIDATED" ? finding.severity_proposed : null,
                    );
                    const exact = finding.n2_quote_status === "N2_EXACT_MATCH" &&
                      typeof finding.source_quote === "string" && finding.source_quote.trim().length > 0;
                    return (
                      <li key={finding.finding_key}>
                        <article className="space-y-2 rounded-xl border p-4" data-testid="n4-proposed-finding">
                          <div className="flex flex-wrap gap-2">
                            <Badge variant="outline">Proposed, not approved</Badge>
                            <Badge variant="outline" data-testid="n4-severity"
                              title={severity.proposed ? REVIEW_COPY.proposedSeverityNote : undefined}>{severity.label}</Badge>
                            <FindingEvidenceBadge exact={exact} pdfStatus={finding.original_pdf_quote_status}
                              pageStatus={finding.page_status} page={finding.page_start}
                              pageEnd={finding.page_end} testId="n4-evidence-badge" />
                          </div>
                          <h4 className="font-semibold">{finding.title}</h4>
                          <p className="text-sm" data-testid="n4-risk-interpretation">
                            <span className="font-medium">Business summary (AI proposal): </span>
                            {brief(finding.interpretation)}
                          </p>
                          {consequences ? <p className="text-sm">
                            <span className="font-medium">Consecuencias (estimación de IA): </span>{consequences}
                          </p> : null}
                          <p className="text-sm">Referencia contractual: {finding.clause_ref?.trim() || "No indicada"}</p>
                          <details className="rounded border border-dashed p-3 text-sm">
                            <summary className="cursor-pointer font-medium">
                              Review full analysis, clause and source evidence
                            </summary>
                            <div className="mt-3 space-y-2">
                              <p className="whitespace-pre-wrap">Full AI interpretation: {finding.interpretation || "Not assessed."}</p>
                              {exact ? <blockquote className="border-l-2 pl-3 italic">{finding.source_quote}</blockquote> : null}
                            </div>
                          </details>
                        </article>
                      </li>
                    );
                  })}
                </ul>
              </section>
            ))}
          </section>

          <nav className="flex justify-between gap-4" aria-label="Páginas de hallazgos">
            <Button variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 100))}>
              Previous
            </Button>
            <Button variant="outline" disabled={data.total_findings === null || offset + 100 >= data.total_findings}
              onClick={() => setOffset(offset + 100)}>Next</Button>
          </nav>
        </>
      ) : null}
    </main>
  );
}
