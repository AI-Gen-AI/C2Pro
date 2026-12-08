"use client";

import { useParams } from "next/navigation";
import Link from "next/link";
import { AlertTriangle, Gauge, RadioTower, Wallet } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { AnalysisProgressTracker } from "@/components/features/analysis/AnalysisProgressTracker";
import { ProjectSourceEvidenceCard } from "@/components/features/analysis/ProjectSourceEvidenceCard";
import {
  SingleDocumentHealth,
  coherenceSubscoreIsIncorporated,
} from "@/components/features/health/SingleDocumentHealth";
import { deriveTripletChecklist } from "@/components/features/documents/TripletChecklist";
import { selectiveStatusLabel } from "@/lib/pilot-review/selective-status";
import { useSelectiveRun } from "@/lib/pilot-review/use-selective-run";
import { dimensionList } from "@/lib/dimension-labels";
import { alertSeverityPresentation } from "@/lib/alerts/alert-presentation";
import { useProjectCoherenceActions } from "@/hooks/useProjectCoherenceActions";
import { useProjectDocuments } from "@/hooks/useProjectDocuments";
import { useListProjectAlertsApiV1AlertsProjectsProjectIdGet } from "@/lib/api/generated/alerts/alerts";
import { useGetCoherenceDashboardApiCoherenceDashboardProjectIdGet } from "@/lib/api/generated/coherence-dashboard/coherence-dashboard";
import { useGetProjectHealthApiV1ProjectsProjectIdHealthGet } from "@/lib/api/generated/project-health/project-health";
import type { AlertResponse } from "@/lib/api/generated/models";

type DashboardExtras = {
  score_version?: unknown;
  score_missing_dimensions?: unknown;
};

function numberValue(value: unknown) {
  return typeof value === "number" ? value : Number(value ?? 0);
}

function objectValue(value: unknown) {
  return value && typeof value === "object"
    ? (value as Record<string, number | null | undefined>)
    : {};
}

function stringArrayValue(value: unknown) {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
}

function errorMessage(
  dashboardError: unknown,
  alertsError: unknown,
) {
  if (dashboardError instanceof Error && dashboardError.message) {
    return dashboardError.message;
  }

  if (alertsError instanceof Error && alertsError.message) {
    return alertsError.message;
  }

  return "No se pudo cargar el resumen del análisis";
}

/**
 * Test Suite ID: TASK-1347, TASK-OPS-DOCFLOW-010
 * Route Coverage: Project analysis route uses generated backend queries.
 */
/**
 * Why a Coherence readout is suppressed.
 *
 * The Health contract records only whether a coherence subscore was
 * INCORPORATED; it does not say why one was not. Absence can mean insufficient
 * evidence, not evaluated, evaluated and failed, or simply not incorporated --
 * so a loaded vector without that evidence licenses only "unavailable", never a
 * verdict on this analysis. Loading or an error means we do not know yet, which
 * is a different thing again.
 *
 * A richer contract (availability / eligible_pair_count / scope /
 * reason_if_unavailable) is a governed P1 follow-up; until it exists this stays
 * neutral rather than asserting more than the contract proves.
 */
type CoherenceSuppressionReason =
  | "loading"
  | "unverified"
  | "coherence_unavailable"
  | "contract_pending_approval"
  | "contract_rejected"
  | "insufficient_evidence"
  | "not_evaluated";

function resolveCoherenceSuppressionReason({
  loading,
  errored,
  hasVector,
  scoreReason,
}: {
  loading: boolean;
  errored: boolean;
  hasVector: boolean;
  scoreReason?: string | null;
}): CoherenceSuppressionReason {
  if (loading) return "loading";
  // Only an exact backend reason licenses naming an approval blocker.
  if (scoreReason === "contract_pending_approval") return "contract_pending_approval";
  // S3: the persisted dashboard now carries WHY a Score is withheld; each reason has its own copy and none is a 0.
  if (scoreReason === "contract_rejected") return "contract_rejected";
  if (scoreReason === "not_evaluated") return "not_evaluated";
  if (typeof scoreReason === "string" && scoreReason.startsWith("insufficient")) return "insufficient_evidence";
  if (!errored && hasVector) return "coherence_unavailable";
  return "unverified";
}

/** One copy string per reason, so the mapping stays exhaustive by type. */
const COHERENCE_SUPPRESSION_COPY: Record<CoherenceSuppressionReason, string> = {
  loading: "Comprobando si la coherencia está disponible para este proyecto…",
  unverified: "No se pudo comprobar si la coherencia está disponible.",
  coherence_unavailable:
    "La coherencia aún no está disponible para este análisis. Depende de que haya " +
    "evidencia suficiente para contrastar los documentos entre sí.",
  contract_pending_approval:
    "Contrato pendiente de aprobación. No se ha evaluado la coherencia y no habrá índice hasta que se revise el contrato.",
  contract_rejected:
    "Se rechazó el contrato. No se ha evaluado la coherencia y no habrá índice hasta que se suba y apruebe uno nuevo.",
  insufficient_evidence:
    "Se evaluó la coherencia, pero la evidencia no basta para calcular un índice. No se muestra ninguno; no equivale a cero.",
  not_evaluated:
    "Aún no se ha evaluado la coherencia de este proyecto. No hay índice y no se supone ninguno.",
};

export default function AnalysisPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;

  const {
    data: dashboard,
    isLoading: dashboardLoading,
    error: dashboardError,
  } = useGetCoherenceDashboardApiCoherenceDashboardProjectIdGet(id);
  // INV-COH: a Coherence number may be shown ONLY on positive evidence that a subscore
  // was actually incorporated. Absence of that evidence — for ANY reason — is not
  // permission to show one, so loading and error suppress the readouts too rather than
  // falling through to the legacy dashboard number.
  const {
    data: healthVector,
    isLoading: healthLoading,
    isError: healthErrored,
  } = useGetProjectHealthApiV1ProjectsProjectIdHealthGet(id, { query: { refetchOnMount: "always" } });
  // A dashboard null must remain null, even if a previously loaded Health
  // snapshot still carries a coherence evidence ref. Never convert null to 0.
  const coherenceScore =
    typeof dashboard?.coherence_score === "number" && Number.isFinite(dashboard.coherence_score)
      ? dashboard.coherence_score
      : null;
  const contractPendingApproval =
    dashboard?.score_reason === "contract_pending_approval" || dashboard?.score_reason === "contract_rejected";
  const showCoherence =
    coherenceScore !== null &&
    !contractPendingApproval &&
    coherenceSubscoreIsIncorporated(healthVector);
  const coherenceSuppressionReason = resolveCoherenceSuppressionReason({
    loading: healthLoading,
    errored: healthErrored,
    hasVector: healthVector != null,
    scoreReason: dashboard?.score_reason,
  });
  const {
    data: alertsResponse,
    isLoading: alertsLoading,
    error: alertsError,
  } = useListProjectAlertsApiV1AlertsProjectsProjectIdGet(id, undefined);
  const { documents } = useProjectDocuments(id);
  const { rerunAnalysis, isRerunningAnalysis } = useProjectCoherenceActions(id);
  const { selective, pendingDecisions } = useSelectiveRun(id);
  const triplet = deriveTripletChecklist(documents, { selective });

  if (dashboardLoading || alertsLoading) {
    return (
      <div className="flex items-center justify-center py-24 text-muted-foreground">
        Cargando el resumen del análisis...
      </div>
    );
  }

  if (dashboardError || alertsError || !dashboard) {
    return (
      <div className="flex items-center justify-center py-24 text-destructive">
        {errorMessage(dashboardError, alertsError)}
      </div>
    );
  }

  const alerts = alertsResponse?.items ?? [];
  const openAlerts = alerts.filter((alert: AlertResponse) => alert.status === "open");
  const documentCount = numberValue(dashboard.document_count);
  const subScores = objectValue(dashboard.sub_scores);
  const dashboardExtras = dashboard as DashboardExtras;
  const scoreVersion =
    typeof dashboardExtras.score_version === "string"
      ? dashboardExtras.score_version
      : null;
  const missingDimensions = stringArrayValue(
    dashboardExtras.score_missing_dimensions,
  );
  const budgetScore =
    !contractPendingApproval && typeof subScores["BUDGET"] === "number"
      ? subScores["BUDGET"]
      : null;
  const budgetValue = budgetScore === null ? "—" : String(budgetScore);
  const budgetTitle =
    contractPendingApproval
      ? selective
        ? "Añade el presupuesto y el cronograma para evaluar la coherencia"
        : "A la espera de la aprobación del contrato para evaluar la coherencia"
      : budgetScore === null
        ? "Requiere un documento de presupuesto"
        : undefined;
  const recentAlerts = openAlerts.slice(0, 3).map((alert: AlertResponse) => ({
    severity: alertSeverityPresentation({
      severity: alert.severity,
      severityStatus: alert.severity_status,
      severityProposed: alert.severity_proposed,
    }).label,
    title: alert.message.split(" — ")[0],
  }));
  const formattedScoreVersion = scoreVersion?.replaceAll("_", " ");

  const statCards = [
    ...(showCoherence
      ? [
          {
            label: "Índice de coherencia",
            value: String(coherenceScore),
            icon: Gauge,
            tone: "text-primary",
          },
        ]
      : []),
    {
      label: "Alertas abiertas",
      value: String(openAlerts.length),
      icon: AlertTriangle,
      tone: "text-warning",
    },
    {
      label: "Documentos",
      value: String(documentCount),
      icon: RadioTower,
      tone: "text-chart-quality",
    },
    {
      label: "Coherencia del presupuesto",
      value: budgetValue,
      title: budgetTitle,
      icon: Wallet,
      tone: "text-chart-budget",
    },
  ];

  return (
    <div className="space-y-5">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-foreground">
            Resumen del análisis
          </h1>
          <p className="text-sm text-muted-foreground">
            Vista actualizada de la coherencia, las alertas y los accesos al análisis de este proyecto.
          </p>
        </div>
        <div className="space-y-2">
          <Button
            type="button"
            className="rounded-xl"
            disabled={!triplet.complete || isRerunningAnalysis}
            title={
              triplet.complete
                ? undefined
                : "Sube el contrato, el presupuesto y el cronograma antes de repetir el análisis."
            }
            onClick={() => void rerunAnalysis()}
          >
            {isRerunningAnalysis ? "Repitiendo..." : "Repetir análisis"}
          </Button>
          {!triplet.complete ? (
            <p className="max-w-xs text-xs text-muted-foreground">
              Sube el contrato, el presupuesto y el cronograma antes de repetir el análisis.
            </p>
          ) : null}
        </div>
      </div>

      <AnalysisProgressTracker projectId={id} />

      <SingleDocumentHealth projectId={id} />

      <ProjectSourceEvidenceCard projectId={id} />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {statCards.map((stat) => {
          const Icon = stat.icon;

          return (
            <Card key={stat.label}>
              <CardContent className="flex items-center gap-4 p-4">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-muted">
                  <Icon className={`h-5 w-5 ${stat.tone}`} strokeWidth={1.5} />
                </div>
                <div>
                  <div className="text-xs font-medium text-muted-foreground">
                    {stat.label}
                  </div>
                  <div className="font-mono text-2xl font-bold">
                    <span title={stat.title}>{stat.value}</span>
                  </div>
                </div>
              </CardContent>
            </Card>
          );
        })}
      </div>

      <div className="grid gap-5 lg:grid-cols-[1.2fr_0.8fr]">
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm font-semibold">
              Situación del análisis
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm text-muted-foreground">
            {showCoherence ? (
              <div className="flex items-center justify-between rounded-md border bg-muted/30 px-3 py-2">
                <span>Coherencia actual</span>
                <span
                  data-testid="analysis-coherence-score"
                  className="font-mono font-semibold text-foreground"
                >
                  {coherenceScore}
                </span>
              </div>
            ) : (
              <p
                data-testid="analysis-coherence-unavailable"
                data-reason={coherenceSuppressionReason}
                className="rounded-md border bg-muted/30 px-3 py-2 text-xs"
              >
                {selective && coherenceSuppressionReason === "contract_pending_approval"
                  ? `${selectiveStatusLabel(pendingDecisions)}. No se ha evaluado la coherencia y no habrá índice hasta que se aporten el presupuesto y el cronograma.`
                  : COHERENCE_SUPPRESSION_COPY[coherenceSuppressionReason]}
                {coherenceSuppressionReason === "contract_rejected" ? (
                  <Link
                    className="ml-2 font-medium underline underline-offset-2"
                    href={`/projects/${id}/documents`}
                    data-testid="analysis-replace-contract-link"
                  >
                    Abrir los documentos del proyecto
                  </Link>
                ) : null}
                {coherenceSuppressionReason === "contract_pending_approval" ? (
                  <Link
                    className="ml-2 font-medium underline underline-offset-2"
                    href={`/projects/${id}/review`}
                    data-testid="analysis-review-contract-link"
                  >
                    Abrir la cola de revisión del proyecto
                  </Link>
                ) : null}
              </p>
            )}
            <div className="flex items-center justify-between rounded-md border bg-muted/30 px-3 py-2">
              <span>Acciones correctivas abiertas</span>
              <span className="font-mono font-semibold text-foreground">
                {openAlerts.length}
              </span>
            </div>
            <div className="flex items-center justify-between rounded-md border bg-muted/30 px-3 py-2">
              <span>Documentos cargados</span>
              <span className="font-mono font-semibold text-foreground">
                {documentCount}
              </span>
            </div>
            {formattedScoreVersion ? (
              <div className="flex items-center justify-between rounded-md border bg-muted/30 px-3 py-2">
                <span>Versión del índice</span>
                <Badge variant="outline" className="capitalize">
                  {formattedScoreVersion}
                </Badge>
              </div>
            ) : null}
            {missingDimensions.length > 0 ? (
              <p className="rounded-md border border-warning/30 bg-warning/10 px-3 py-2 text-warning-foreground">
                Falta evidencia: {dimensionList(missingDimensions)}
              </p>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm font-semibold">
              Alertas recientes
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {recentAlerts.length > 0 ? (
              recentAlerts.map((alert) => (
                <div
                  key={`${alert.severity}-${alert.title}`}
                  className="flex items-center justify-between rounded-md border px-3 py-2"
                >
                  <span className="text-sm text-foreground">{alert.title}</span>
                  <Badge variant="outline" className="capitalize">
                    {alert.severity}
                  </Badge>
                </div>
              ))
            ) : (
              <p className="text-sm text-muted-foreground">
                No hay alertas activas en este proyecto.
              </p>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
