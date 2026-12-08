"use client";

/**
 * Resumen of a project = the review report of its contract analysis.
 *
 * A buyer should understand in two minutes which risks the contract carries and what to ask for in the
 * negotiation: counts by proposed severity, the five most important findings, the 20 EPC controls and the full list
 * grouped by control. Every finding is an AI proposal until a person confirms it, and says so.
 */
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { controlLabel, controlName } from "@/lib/pilot-review/epc-controls";
import { evidenceHref } from "@/lib/pilot-review/evidence-link";
import {
  AI_PROPOSED_LABEL,
  CONTROL_STATUS_LABEL,
  FINDING_TYPE_LABEL,
  GRAVEDADES,
  GRAVEDAD_LABEL,
  controlStatusTable,
  countBySeverity,
  groupByControl,
  needsDecision,
  topFindings,
  type ControlStatus,
  type PilotFinding,
} from "@/lib/pilot-review/findings";
import type { PilotReport } from "@/lib/pilot-review/use-pilot-findings";
import { FindingQuote } from "./FindingSourceLine";
import { ReportExport } from "./ReportExport";
import { formatDateEs, gravedadClass } from "./pilot-ui";

const CONTROL_STATUS_VARIANT: Record<ControlStatus, "success" | "warning" | "destructive" | "outline"> = {
  CUBIERTO: "success",
  CON_RIESGO: "warning",
  AUSENTE: "destructive",
  NO_EVALUADO: "outline",
};

function ProposedBadge({ finding }: Readonly<{ finding: PilotFinding }>) {
  return finding.decision === "CONFIRMED"
    ? <Badge variant="success">Confirmado</Badge>
    : <Badge variant="outline" data-testid={`report-ai-label-${finding.ordinal}`}>{AI_PROPOSED_LABEL}</Badge>;
}

function FindingLine({
  projectId,
  documentId,
  finding,
  expanded,
}: Readonly<{ projectId: string; documentId: string | null; finding: PilotFinding; expanded?: boolean }>) {
  const first = finding.quotes[0];
  return (
    <li className="space-y-2 rounded-md border bg-background p-3" data-testid={`report-finding-${finding.ordinal}`}>
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="outline" className={gravedadClass(finding.severity)}>
          {finding.severity ? `Gravedad ${GRAVEDAD_LABEL[finding.severity].toLowerCase()}` : "Gravedad sin evaluar"}
        </Badge>
        {finding.type ? <Badge variant="secondary">{FINDING_TYPE_LABEL[finding.type]}</Badge> : null}
        <span className="min-w-0 break-words font-medium">{finding.title}</span>
      </div>
      <p className="text-xs text-muted-foreground">{controlLabel(finding.controlId)}</p>
      {finding.summary ? <p className="text-sm">{finding.summary}</p> : null}
      {finding.ask ? (
        <p className="text-sm" data-testid={`report-ask-${finding.ordinal}`}>
          <span className="font-semibold">Qué pedir: </span>{finding.ask}
        </p>
      ) : null}
      {expanded ? finding.quotes.map((quote, index) => (
        <FindingQuote key={`${finding.id}-${index}`} projectId={projectId} documentId={documentId}
          findingId={finding.id} quoteIndex={index} quote={quote} revisionId={finding.revisionId}
          testId={`report-quote-${finding.ordinal}-${index}`} />
      )) : first && documentId ? (
        <Link
          className="text-xs font-medium text-primary underline-offset-4 hover:underline"
          href={evidenceHref({ projectId, documentId, page: first.page, findingId: finding.id, quoteIndex: 0, revisionId: finding.revisionId })}
        >
          Ver en el documento
        </Link>
      ) : null}
      <ProposedBadge finding={finding} />
    </li>
  );
}

export function ReviewReport({
  projectId,
  report,
  isLoading,
  error,
  noAnalysis,
  awaitingDocument = false,
}: Readonly<{
  projectId: string;
  report: PilotReport | null;
  isLoading: boolean;
  error: Error | null;
  noAnalysis: boolean;
  /** Several documents and none chosen: the selector above explains; no report (and no empty state) yet. */
  awaitingDocument?: boolean;
}>) {
  if (awaitingDocument && !report) return null;
  if (isLoading) {
    return <p className="py-6 text-sm text-muted-foreground" data-testid="report-loading">Preparando el informe de revisión…</p>;
  }
  if (error) {
    return (
      <p className="rounded-md border border-destructive/30 bg-destructive/5 p-4 text-sm text-destructive" role="alert">
        No se pudo cargar el informe de revisión. Inténtalo de nuevo en unos minutos.
      </p>
    );
  }
  if (!report || noAnalysis) {
    return (
      <Card data-testid="report-empty">
        <CardContent className="p-6 text-sm text-muted-foreground">
          <p className="font-medium text-foreground">Análisis sin resultados disponibles todavía</p>
          <p className="mt-1">Sube el contrato en Documentos: el informe aparecerá aquí cuando termine el análisis.</p>
        </CardContent>
      </Card>
    );
  }

  const { findings, documentId } = report;
  const counts = countBySeverity(findings);
  const pendingDecision = findings.filter(needsDecision).length;
  const top = topFindings(findings, 5);
  const controls = controlStatusTable(findings, report.coverage);
  const groups = groupByControl(findings);
  const date = formatDateEs(report.createdAt);

  return (
    <div className="space-y-5" data-testid="review-report">
      <header className="space-y-3 rounded-lg border bg-card p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h1 className="text-xl font-bold tracking-tight">Revisión del contrato EPC</h1>
          <p className="text-sm text-muted-foreground" data-testid="report-meta">
            {report.documentName ? `Documento: ${report.documentName}` : "Documento analizado"}
            {date ? ` · ${date}` : ""}
          </p>
        </div>
        {report.selective && report.documentId && report.revisionId ? (
          <ReportExport projectId={projectId} documentId={report.documentId} revisionId={report.revisionId} />
        ) : null}
        <ul className="flex flex-wrap gap-2" aria-label="Hallazgos por gravedad" data-testid="report-counts">
          {GRAVEDADES.map((gravedad) => (
            <li key={gravedad}>
              <Badge variant="outline" className={`${gravedadClass(gravedad)} px-3 py-1 text-sm`}
                data-testid={`report-count-${gravedad}`}>
                {GRAVEDAD_LABEL[gravedad]}: {counts[gravedad]}
              </Badge>
            </li>
          ))}
          {counts.SIN_EVALUAR > 0 ? (
            <li><Badge variant="outline" className="px-3 py-1 text-sm">Sin evaluar: {counts.SIN_EVALUAR}</Badge></li>
          ) : null}
        </ul>
        <p className="text-sm" data-testid="report-decisions">
          <span className="font-semibold">{pendingDecision}</span>{" "}
          {pendingDecision === 1 ? "hallazgo requiere tu decisión" : "hallazgos requieren tu decisión"}
          {" · "}{findings.length} {findings.length === 1 ? "hallazgo en total" : "hallazgos en total"}
        </p>
        {report.integrity === "mismatch" ? (
          <p className="rounded-md border border-warning/40 bg-warning/10 p-2 text-sm" role="status"
            data-testid="report-integrity">
            Resultados incompletos: no uses estos totales para decidir. Recarga la página; si continúa, contacta con soporte.
          </p>
        ) : null}
        {findings.length === 0 && report.integrity === "ok" ? (
          <p className="rounded-md border bg-muted/40 p-2 text-sm" role="status" data-testid="report-no-findings">
            Análisis completado sin hallazgos propuestos. Comprueba los 20 controles: sin hallazgos no significa sin riesgo.
          </p>
        ) : null}
        <p className="text-xs text-muted-foreground">
          {AI_PROPOSED_LABEL}. La IA propone los hallazgos y su gravedad. Los hallazgos confirmados llevan tu decisión; el resto no está validado por ti.
        </p>
      </header>

      <section aria-labelledby="report-top" className="space-y-2">
        <h2 id="report-top" className="text-lg font-semibold">Riesgos prioritarios para negociar</h2>
        {top.length === 0 ? (
          <p className="text-sm text-muted-foreground">No se han propuesto riesgos de gravedad crítica o alta en este análisis.</p>
        ) : (
          <ol className="grid gap-3 lg:grid-cols-2" data-testid="report-top-list">
            {top.map((finding) => (
              <FindingLine key={finding.id} projectId={projectId} documentId={documentId} finding={finding} />
            ))}
          </ol>
        )}
      </section>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-lg">Cobertura de los 20 controles EPC</CardTitle>
        </CardHeader>
        <CardContent className="overflow-x-auto">
          <table className="w-full text-sm" data-testid="report-controls">
            <caption className="sr-only">Estado de cada control del contrato</caption>
            <thead>
              <tr className="border-b text-left text-xs text-muted-foreground">
                <th className="py-2 pr-3 font-medium">Control</th>
                <th className="py-2 pr-3 font-medium">Estado</th>
                <th className="py-2 text-right font-medium">Hallazgos</th>
              </tr>
            </thead>
            <tbody>
              {controls.map((row) => (
                <tr key={row.controlId} className="border-b last:border-0" data-testid={`report-control-${row.controlId}`}>
                  <td className="py-2 pr-3">{row.controlId} · {controlName(row.controlId)}</td>
                  <td className="py-2 pr-3">
                    <Badge variant={CONTROL_STATUS_VARIANT[row.status]}>{CONTROL_STATUS_LABEL[row.status]}</Badge>
                  </td>
                  <td className="py-2 text-right font-mono">{row.count}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-xs text-muted-foreground">
            Con riesgo: riesgo señalado por la IA. Ausente: elemento esperado no encontrado por la IA. Cubierto: control declarado cubierto por el análisis. No evaluado: evaluación insuficiente. Ningún estado equivale a aprobar el contrato.
          </p>
        </CardContent>
      </Card>

      <section aria-labelledby="report-all" className="space-y-3">
        <h2 id="report-all" className="text-lg font-semibold">Todos los hallazgos</h2>
        {groups.map((group) => (
          <div key={group.controlId ?? "none"} className="space-y-2" data-testid={`report-group-${group.controlId ?? "none"}`}>
            <h3 className="text-sm font-semibold">
              {controlLabel(group.controlId)} · {group.findings.length}{" "}
              {group.findings.length === 1 ? "hallazgo" : "hallazgos"}
            </h3>
            <ul className="space-y-2">
              {group.findings.map((finding) => (
                <FindingLine key={finding.id} projectId={projectId} documentId={documentId} finding={finding} expanded />
              ))}
            </ul>
          </div>
        ))}
      </section>
    </div>
  );
}
