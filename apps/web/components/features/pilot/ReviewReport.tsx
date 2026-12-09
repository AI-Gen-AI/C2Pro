"use client";

/**
 * Resumen of a project = the review report of its contract analysis.
 *
 * A buyer should understand in two minutes which risks the contract carries and what to ask for in the negotiation:
 * the KPI strip, the five most important findings as a risk register, and a pointer to the full register (Alertas).
 * Every finding is an AI proposal until a person confirms it, and says so.
 */
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import {
  AI_PROPOSED_LABEL,
  controlStatusTable,
  countBySeverity,
  needsDecision,
  topFindings,
} from "@/lib/pilot-review/findings";
import { countDecisions, decisionCountsLine } from "@/lib/pilot-review/risk-register";
import { useFindingDecision } from "@/lib/pilot-review/use-finding-decision";
import type { PilotReport } from "@/lib/pilot-review/use-pilot-findings";
import { AiNotice } from "./AiNotice";
import { ReportExport } from "./ReportExport";
import { RiskRegister } from "./RiskRegister";
import { formatDateEs, gravedadClass } from "./pilot-ui";

const PHASE_LABEL: Record<string, string> = {
  OFERTA: "Oferta",
  NEGOCIACION: "Negociación pre-firma",
  NEGOCIACION_PRE_FIRMA: "Negociación pre-firma",
  FIRMADO: "Firmado",
  EJECUCION: "Ejecución",
};

/** "Fase del proyecto": only a recognised value of the project's `phase` field; the API may not expose it yet. */
export function phaseLabel(phase: unknown): string | null {
  if (typeof phase !== "string") return null;
  return PHASE_LABEL[phase.trim().toUpperCase()] ?? null;
}

function Kpi({ label, value, testId, className }: Readonly<{ label: string; value: number; testId: string; className?: string }>) {
  return (
    <li className={`rounded-md border px-3 py-2 ${className ?? ""}`} data-testid={testId}>
      <p className="text-2xl font-bold tabular-nums">{value}</p>
      <p className="text-xs text-muted-foreground">{label}</p>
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
  phase = null,
}: Readonly<{
  projectId: string;
  report: PilotReport | null;
  isLoading: boolean;
  error: Error | null;
  noAnalysis: boolean;
  /** Several documents and none chosen: the selector above explains; no report (and no empty state) yet. */
  awaitingDocument?: boolean;
  /** The project's phase when the API exposes one; nothing is rendered otherwise. */
  phase?: unknown;
}>) {
  const decide = useFindingDecision(projectId);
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
  const missingSections = (report.sectionCoverage ?? []).filter((row) => row.status === "NOT_EXAMINED");
  const missingControls = report.unexaminedControls ?? [];
  const coverageStatus = report.coverageStatus ?? (report.selective ? "UNKNOWN" : "LEGACY");
  const unknownCoverage = coverageStatus === "UNKNOWN";
  const partialCoverage = unknownCoverage || coverageStatus === "COMPLETE_WITH_GAPS" || missingSections.length > 0 || missingControls.length > 0;
  const legacyCoverage = coverageStatus === "LEGACY" && !partialCoverage;
  const counts = countBySeverity(findings);
  // The server's published counts win; otherwise they are derived from the rows (never guessed).
  const decisions = report.decisionCounts ?? countDecisions(findings);
  const pendingDecision = report.decisionCounts ? decisions.pendingDecision : findings.filter(needsDecision).length;
  const confirmed = decisions.confirmedHuman;
  const autoAccepted = decisions.acceptedAuto;
  const dismissed = decisions.dismissed;
  const top = topFindings(findings, 5);
  const controls = controlStatusTable(findings, report.coverage);
  const byState = (state: string) => controls.filter((row) => row.status === state).length;
  const date = formatDateEs(report.createdAt);
  const phaseText = phaseLabel(phase);
  const alertsHref = `/projects/${projectId}/alerts`;

  return (
    <div className="space-y-5" data-testid="review-report">
      <header className="space-y-3 rounded-lg border bg-card p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h1 className="text-xl font-bold tracking-tight">Revisión del contrato EPC</h1>
          <p className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground" data-testid="report-meta">
            <span>
              {report.documentName ? `Contrato: ${report.documentName}` : "Contrato analizado"}
              {date ? ` · ${date}` : ""}
            </span>
            {phaseText ? <Badge variant="secondary" data-testid="report-phase">Fase: {phaseText}</Badge> : null}
          </p>
        </div>
        {report.selective && report.documentId && report.revisionId ? (
          <ReportExport projectId={projectId} documentId={report.documentId} revisionId={report.revisionId} />
        ) : null}
        <ul className="grid grid-cols-2 gap-2 sm:grid-cols-6" aria-label="Resumen de hallazgos" data-testid="report-counts">
          <Kpi label="Críticos" value={counts.CRITICA} testId="report-count-CRITICA" className={gravedadClass("CRITICA")} />
          <Kpi label="Altos" value={counts.ALTA} testId="report-count-ALTA" className={gravedadClass("ALTA")} />
          <Kpi label="Pendientes de tu decisión" value={pendingDecision} testId="report-decisions" />
          <Kpi label="Confirmados por ti" value={confirmed} testId="report-confirmed" />
          <Kpi label="Aceptados por C2Pro" value={autoAccepted} testId="report-auto-accepted" />
          <Kpi label="No proceden" value={dismissed} testId="report-dismissed" />
        </ul>
        <p className="text-sm" data-testid="report-decision-line">
          {decisionCountsLine({ confirmedHuman: confirmed, acceptedAuto: autoAccepted, dismissed, pendingDecision })}
        </p>
        <AiNotice />
        {report.integrity === "mismatch" ? (
          <p className="rounded-md border border-warning/40 bg-warning/10 p-2 text-sm" role="status"
            data-testid="report-integrity">
            Resultados incompletos: no uses estos totales para decidir. Recarga la página; si continúa, contacta con soporte.
          </p>
        ) : null}
        {partialCoverage ? (
          <div className="rounded-md border border-warning/40 bg-warning/10 p-3 text-sm" role="status" data-testid="report-partial-coverage">
            <p className="font-semibold">{unknownCoverage ? "Cobertura no acreditada" : "Análisis completado con cobertura parcial"}</p>
            {!report.sectionCoverage?.length ? <p>El inventario completo de páginas no está disponible o no es válido.</p> : null}
            {missingSections.length > 0 ? (
              <p>Páginas no examinadas: {missingSections.map((row) =>
                row.pageStart === row.pageEnd ? String(row.pageStart) : `${row.pageStart}–${row.pageEnd}`).join(", ")}.</p>
            ) : null}
            {missingControls.length > 0 ? <p>Controles sin conclusión: {missingControls.join(", ")}.</p> : null}
            <p>Revisión manual pendiente. Reconocer el aviso en Revisión no convierte estas páginas o controles en examinados.</p>
          </div>
        ) : null}
        {legacyCoverage ? (
          <p className="text-sm text-muted-foreground" role="status" data-testid="report-legacy-coverage">
            Resultado histórico sin inventario acreditado de páginas; no permite confirmar cobertura total.
          </p>
        ) : null}
        {findings.length === 0 && report.integrity === "ok" ? (
          <p className="rounded-md border bg-muted/40 p-2 text-sm" role="status" data-testid="report-no-findings">
            {partialCoverage
              ? (unknownCoverage || !report.sectionCoverage?.length
                ? "No se muestran hallazgos propuestos; la cobertura no está acreditada."
                : "Sin hallazgos propuestos en las partes examinadas.")
              : legacyCoverage ? "Resultado sin hallazgos propuestos." : "Análisis completado sin hallazgos propuestos."} Comprueba los 20 controles: sin hallazgos no significa sin riesgo.
          </p>
        ) : null}
        <p className="text-xs text-muted-foreground">
          {AI_PROPOSED_LABEL}. La IA propone los hallazgos y su gravedad. Los confirmados llevan tu decisión; los «Aceptados por C2Pro» cuentan como riesgos vigentes pero ninguna persona los ha validado.
        </p>
      </header>

      <section aria-labelledby="report-top" className="space-y-2">
        <h2 id="report-top" className="text-lg font-semibold">Riesgos prioritarios para negociar</h2>
        {top.length === 0 ? (
          <p className="text-sm text-muted-foreground">{unknownCoverage || (partialCoverage && !report.sectionCoverage?.length)
            ? "No se muestran riesgos críticos o altos; la cobertura no está acreditada."
            : partialCoverage ? "No se han propuesto riesgos de gravedad crítica o alta en las partes examinadas."
            : "No se han propuesto riesgos de gravedad crítica o alta en este análisis."}</p>
        ) : (
          <RiskRegister projectId={projectId} findings={top} documentId={documentId} variant="top"
            onDecide={report.selective ? decide : undefined} testId="report-top-list" />
        )}
        <Link className="inline-block text-sm font-medium text-primary underline-offset-4 hover:underline"
          href={alertsHref} data-testid="report-all-link">
          Ver todos los hallazgos ({findings.length})
        </Link>
      </section>

      <p className="text-sm text-muted-foreground" data-testid="report-controls-summary">
        <Link className="font-medium text-primary underline-offset-4 hover:underline" href={`${alertsHref}#controles-epc`}>
          20 controles: {byState("CON_RIESGO")} con riesgo · {byState("AUSENTE")} ausentes · {byState("CUBIERTO")} tratados · {byState("NO_EVALUADO")} sin conclusión
        </Link>
      </p>
    </div>
  );
}
