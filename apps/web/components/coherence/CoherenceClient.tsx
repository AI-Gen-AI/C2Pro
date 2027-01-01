"use client";

import { useState } from "react";
import Link from "next/link";
import { AlertTriangle } from "lucide-react";
import { cn } from "@/lib/utils";
import { CoherenceGauge } from "@/components/coherence/CoherenceGauge";
import { ScoreCard } from "@/components/coherence/ScoreCard";
import { BreakdownChart } from "@/components/coherence/BreakdownChart";
import { RadarView } from "@/components/coherence/RadarView";
import { AlertsDistribution } from "@/components/coherence/AlertsDistribution";
import { CategoryDetail } from "@/components/coherence/CategoryDetail";
import { CategoryV2Panel } from "@/components/coherence/CategoryV2Panel";
import type { DashboardSummary } from "@/lib/api/contracts";
import { ScoreVersionBadge } from "@/components/coherence/ScoreVersionBadge";
import { ProjectedCoherencePanel } from "@/components/coherence/ProjectedCoherencePanel";
import { TriadDiscrepancies } from "@/components/coherence/TriadDiscrepancies";
import { categoryHasEvidence, isCoherenceEngineAlert } from "@/lib/coherence/triad-discrepancies";
import { CoherenceNotReadyCard } from "@/components/coherence/CoherenceNotReadyCard";
import { dimensionList } from "@/lib/dimension-labels";
import { useListProjectAlertsApiV1AlertsProjectsProjectIdGet } from "@/lib/api/generated/alerts/alerts";
import type { AlertResponse } from "@/lib/api/generated/models";
import {
  alertSeverityPresentation,
  hasActiveScoreWithheldAlert,
  SCORE_UNAVAILABLE_LABEL,
} from "@/lib/alerts/alert-presentation";

const LABELS: Record<string, string> = {
  SCOPE: "Alcance",
  BUDGET: "Presupuesto",
  QUALITY: "Calidad",
  TECHNICAL: "Técnico",
  LEGAL: "Legal",
  TIME: "Plazo",
};

type ViewMode = "breakdown" | "radar" | "alerts";

const VIEW_LABELS: Record<ViewMode, string> = { breakdown: "Desglose", radar: "Radar", alerts: "Alertas" };

interface CoherenceClientProps {
  summary: DashboardSummary;
}

export function CoherenceClient({ summary }: CoherenceClientProps) {
  const [selectedCat, setSelectedCat] = useState<string | null>(null);
  const [view, setView] = useState<ViewMode>("breakdown");
  const {
    data: alertsResponse,
    isLoading: alertsLoading,
    error: alertsError,
  } = useListProjectAlertsApiV1AlertsProjectsProjectIdGet(summary.project_id, undefined);
  const alerts = alertsResponse?.items ?? [];
  const alertsAvailable = !alertsLoading && !alertsError;
  // An active "Coherence Score withheld" alert and a number cannot be shown together.
  const scoreWithheldByAlert = alertsAvailable && hasActiveScoreWithheldAlert(alerts);
  const score =
    summary.evaluation_is_stale !== true && !scoreWithheldByAlert && typeof summary.coherence_score === "number"
      ? summary.coherence_score
      : null;
  const hasScore = score !== null;
  const missingDimensions = summary.score_missing_dimensions ?? [];
  // The distribution counts coherence-engine alerts only: contract-review findings live in Resumen/Alertas.
  const coherenceAlerts = alerts.filter(isCoherenceEngineAlert);
  const severityCounts = coherenceAlerts.reduce(
    (counts: { critical: number; high: number; medium: number; low: number }, alert: AlertResponse) => {
      // Only assessed severities are counted: an unassessed finding's stored placeholder is not "low".
      const severity = alertSeverityPresentation({
        severity: alert.severity,
        severityStatus: alert.severity_status,
        severityProposed: alert.severity_proposed,
      });
      if (severity.status === "ASSESSED" && severity.level) {
        counts[severity.level] += 1;
      }
      return counts;
    },
    { critical: 0, high: 0, medium: 0, low: 0 },
  );
  const alertCountByCategory = alerts.reduce<Record<string, number>>((counts: Record<string, number>, alert: AlertResponse) => {
    const current = counts[alert.category];
    counts[alert.category] = (current === undefined ? 0 : current) + 1;
    return counts;
  }, {});
  // ADR-009 §18: an unloaded/errored alert list means the count is unknown,
  // not zero — return null so ScoreCard/CategoryDetail render it as absent.
  const alertCountFor = (category: string): number | null => {
    if (!alertsAvailable) return null;
    const count = alertCountByCategory[category];
    return count === undefined ? 0 : count;
  };

  // A category without evidence (null, or the placeholder 0) is never plotted as a score of 0.
  const evidencedEntries = Object.entries(summary.sub_scores).filter(([, score]) => categoryHasEvidence(score));
  const areasTotal = Object.keys(LABELS).length;
  const areasCovered = Object.keys(LABELS).filter((k) => categoryHasEvidence(summary.sub_scores[k])).length;
  const partialIndex = areasCovered < areasTotal;

  const barData = evidencedEntries.map(([k, score]) => ({
    name: LABELS[k] ?? k,
    score,
  }));

  const radarData = evidencedEntries.map(([k, score]) => ({
    category: LABELS[k] ?? k,
    score,
    target: 80,
  }));

  // ADR-009 §18: nulls last; never NaN-coerce via `a - b` on partial coverage.
  const catEntries = Object.entries(summary.sub_scores).sort(
    ([, a], [, b]) => {
      if (a === null && b === null) return 0;
      if (a === null) return 1;
      if (b === null) return -1;
      return a - b;
    },
  );

  // No score = the contract triad is incomplete (or the index is withheld): ONE card says what Coherencia does, which
  // documents are in and what to do next. Never score tiles, radar, exposure tables or a projection on top of it:
  // for a buyer that reads as "your contract scores 0/100 everywhere". A stale evaluation keeps its own screen.
  if (!hasScore && summary.evaluation_is_stale !== true) {
    return <CoherenceNotReadyCard projectId={summary.project_id} missingDimensions={missingDimensions} />;
  }

  return (
    <>
      {!hasScore ? (
        <div className="rounded-md border border-amber-300 bg-amber-50 px-4 py-4 text-sm text-amber-950">
          <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
            <div className="flex gap-3">
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" aria-hidden />
              <div>
                <p className="font-semibold">
                  Aporta las dimensiones que faltan para obtener el índice de coherencia completo
                </p>
                <p className="mt-1 text-amber-900/80">
                  Índice retenido: a esta auditoría le falta{" "}
                  <span className="font-semibold">
                    {missingDimensions.length > 0
                      ? dimensionList(missingDimensions)
                      : "evidencia de cronograma o de presupuesto"}
                  </span>
                  . Súbela para obtener el índice de coherencia completo.
                </p>
              </div>
            </div>
            <Link
              className="inline-flex h-9 items-center justify-center rounded-md bg-amber-900 px-3 text-xs font-semibold text-white transition-colors hover:bg-amber-800"
              href={`/projects/${summary.project_id}/documents`}
            >
              Subir cronograma y presupuesto
            </Link>
          </div>
        </div>
      ) : null}

      <TriadDiscrepancies projectId={summary.project_id} alerts={alertsAvailable ? alerts : null} loading={alertsLoading} />

      <section className="space-y-5" aria-labelledby="coherence-index-heading" data-testid="coherence-index-section">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <h3 id="coherence-index-heading" className="text-lg font-semibold">
            Índice de coherencia (orientativo)
          </h3>
          <ScoreVersionBadge scoreVersion={summary.score_version} />
        </div>
        <div className="flex gap-2">
          {(["breakdown", "radar", "alerts"] as ViewMode[]).map((v) => (
            <button
              key={v}
              onClick={() => setView(v)}
              className={cn(
                "rounded-md border px-3 py-1.5 text-xs font-medium transition-all duration-150",
                view === v
                  ? "border-primary bg-primary/10 text-primary"
                  : "border-border bg-card text-muted-foreground hover:text-foreground",
              )}
            >
              {VIEW_LABELS[v]}
            </button>
          ))}
        </div>
      </div>

      {summary.includes_auto_accepted === true && summary.includes_auto_accepted_label ? (
        <p className="rounded-md border bg-muted/40 px-3 py-2 text-xs text-muted-foreground"
          data-testid="coherence-auto-accepted-label">
          Resultado: {summary.includes_auto_accepted_label}.
        </p>
      ) : null}

      <ProjectedCoherencePanel
        summary={
          summary.evaluation_is_stale === true || scoreWithheldByAlert
            ? { ...summary, trusted_score: null, coherence_score: null }
            : summary
        }
      />

      <div className="grid gap-5 lg:grid-cols-[280px_1fr]">
        {hasScore ? (
          <CoherenceGauge
            score={score}
            documentsAnalyzed={summary.document_count}
            dataPointsChecked={summary.alert_count}
            partial={partialIndex ? { covered: areasCovered, total: areasTotal } : undefined}
          />
        ) : scoreWithheldByAlert ? (
          <div
            className="flex min-h-[230px] flex-col items-center justify-center rounded-md border border-dashed bg-card p-6 text-center shadow-sm"
            data-testid="coherence-score-unavailable"
          >
            <div className="text-2xl font-bold text-muted-foreground">{SCORE_UNAVAILABLE_LABEL}</div>
            <p className="mt-2 text-sm font-medium">Índice de coherencia retenido</p>
            <p className="mt-1 max-w-[220px] text-xs leading-relaxed text-muted-foreground">
              Hay una alerta activa de auditoría incompleta. Complétala o resuélvela en Alertas para ver el índice.
            </p>
          </div>
        ) : (
          <div className="flex min-h-[230px] flex-col items-center justify-center rounded-md border border-dashed bg-card p-6 text-center shadow-sm">
            <div className="font-mono text-[40px] font-bold leading-none text-muted-foreground">
              --
            </div>
            <p className="mt-2 text-sm font-medium">Índice retenido</p>
            <p className="mt-1 max-w-[220px] text-xs leading-relaxed text-muted-foreground">
              Aporta el contrato, el cronograma y el presupuesto completos para calcularlo.
            </p>
          </div>
        )}
        <div className="rounded-md border bg-card p-5 shadow-sm">
          {view === "breakdown" && <BreakdownChart data={barData} />}
          {view === "radar" && <RadarView data={radarData} />}
          {view === "alerts" && (
            alertsAvailable && coherenceAlerts.length > 0 ? (
              <AlertsDistribution
                critical={severityCounts.critical}
                high={severityCounts.high}
                medium={severityCounts.medium}
                low={severityCounts.low}
              />
            ) : (
              <div className="flex min-h-[190px] flex-col items-center justify-center rounded-md border border-dashed bg-muted/20 p-6 text-center">
                <p className="text-sm font-medium text-foreground">
                  {alertsLoading ? "Cargando alertas" : alertsAvailable ? "Sin alertas de coherencia" : "Sin datos de alertas"}
                </p>
                <p className="mt-1 max-w-sm text-xs text-muted-foreground">
                  {alertsLoading
                    ? "La distribución de alertas aparecerá cuando estén disponibles los datos."
                    : alertsAvailable
                      ? "No hay alertas de coherencia activas en este proyecto."
                      : "La distribución de alertas necesita las alertas actuales del proyecto."}
                </p>
              </div>
            )
          )}
        </div>
      </div>

      {summary.categories_v2 ? (
        <CategoryV2Panel payload={summary.categories_v2} />
      ) : (
        <>
          <div>
            <h3 className="mb-3 text-sm font-semibold">Desglose por categorías</h3>
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {catEntries.map(([cat, score]) => (
                <ScoreCard
                  key={cat}
                  category={cat}
                  score={score}
                  weight={summary.weights_used[cat] ?? 0}
                  alertCount={alertCountFor(cat)}
                  selected={selectedCat === cat}
                  onClick={() => setSelectedCat(selectedCat === cat ? null : cat)}
                />
              ))}
            </div>
          </div>

          {selectedCat && categoryHasEvidence(summary.sub_scores[selectedCat]) && (
            <CategoryDetail
              category={selectedCat}
              score={summary.sub_scores[selectedCat] as number}
              weight={summary.weights_used[selectedCat] ?? 0}
              alertCount={alertCountFor(selectedCat)}
              onClose={() => setSelectedCat(null)}
            />
          )}
        </>
      )}
      </section>
    </>
  );
}
