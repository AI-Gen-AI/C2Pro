'use client';

import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Progress } from '@/components/ui/progress';
import {
  Gauge,
  AlertTriangle,
  FileText,
  DollarSign,
  ArrowRight,
} from 'lucide-react';
import { useGetCoherenceDashboardApiCoherenceDashboardProjectIdGet } from '@/lib/api/generated/coherence-dashboard/coherence-dashboard';
import { useListProjectAlertsApiV1AlertsProjectsProjectIdGet } from '@/lib/api/generated/alerts/alerts';
import { useProject } from '@/hooks/useProject';
import { useState } from 'react';
import { DocumentSelector } from '@/components/features/pilot/DocumentSelector';
import { ReviewReport } from '@/components/features/pilot/ReviewReport';
import { TechnicalDetail } from '@/components/ui/technical-detail';
import { friendlyError, statusLabelEs } from '@/lib/ui/user-messages';
import { usePilotFindings } from '@/lib/pilot-review/use-pilot-findings';
import { useSelectiveRun } from '@/lib/pilot-review/use-selective-run';
import { useProjectDocuments } from '@/hooks/useProjectDocuments';
import { TripletChecklist, deriveTripletChecklist } from '@/components/features/documents/TripletChecklist';
import { ExposurePanel } from '@/components/coherence/ExposurePanel';
import type { AlertResponse } from '@/lib/api/generated/models';
import {
  alertSeverityPresentation,
  hasActiveScoreWithheldAlert,
  isSystemGatingAlert,
  SCORE_UNAVAILABLE_LABEL,
} from '@/lib/alerts/alert-presentation';
import {
  ALERTS_NOT_EVALUATED_MESSAGE,
  NOT_EVALUATED_LABEL,
  scoreOrNull,
} from '@/lib/evaluation-state';

type DashboardScoreSource = {
  sub_scores?: unknown;
};

function numberValue(value: unknown) {
  return typeof value === 'number' ? value : Number(value ?? 0);
}

function objectValue(value: unknown) {
  return value && typeof value === 'object'
    ? (value as Record<string, number | null | undefined>)
    : {};
}

function errorMessage(dashboardError: unknown, alertsError: unknown) {
  return friendlyError(dashboardError ?? alertsError, 'No se pudo cargar el resumen del proyecto');
}

function alertDotClass(severity: string | null | undefined) {
  if (severity === 'critical') {
    return 'bg-destructive animate-pulse-critical';
  }

  if (severity === 'high') {
    return 'bg-warning';
  }

  return 'bg-warning/60';
}

function alertBadgeVariant(severity: string | null | undefined) {
  if (severity === 'critical') {
    return 'destructive';
  }

  if (severity === 'high') {
    return 'warning';
  }

  return 'secondary';
}

/**
 * Test Suite ID: TASK-1347
 * Route Coverage: Project overview route uses generated backend queries.
 */
function ProjectIndicators({ id }: Readonly<{ id: string }>) {

  const {
    data: dashboard,
    isLoading: dashboardLoading,
    error: dashboardError,
  } = useGetCoherenceDashboardApiCoherenceDashboardProjectIdGet(id);
  const {
    data: alertsResponse,
    isLoading: alertsLoading,
    error: alertsError,
  } = useListProjectAlertsApiV1AlertsProjectsProjectIdGet(id, undefined);
  const { data: project } = useProject(id);
  const { documents } = useProjectDocuments(id);
  const { selective, pendingDecisions } = useSelectiveRun(id);

  const isLoading = dashboardLoading || alertsLoading;
  const hasError = dashboardError || !dashboard;

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-24 text-muted-foreground">
        Cargando el resumen del proyecto…
      </div>
    );
  }

  if (hasError) {
    return (
      <div className="flex flex-col items-center justify-center py-24 text-destructive" role="alert">
        {errorMessage(dashboardError, alertsError)}
        <TechnicalDetail error={dashboardError ?? alertsError} />
      </div>
    );
  }

  const alerts = alertsResponse?.items ?? [];
  const openAlerts = alerts.filter((alert: AlertResponse) => alert.status === 'open');
  const alertsUnavailable = Boolean(alertsError);
  
  // null/missing = no coherence evaluation produced a score: never rendered as 0.
  // An active "Coherence Score withheld" alert and a number cannot be shown together:
  // while it is open the score is unavailable, whatever the dashboard returned.
  const scoreWithheldByAlert = !alertsUnavailable && hasActiveScoreWithheldAlert(alerts);
  const coherenceScore = dashboard.evaluation_is_stale === true || scoreWithheldByAlert
    ? null
    : scoreOrNull(dashboard.coherence_score);
  const coherenceEvaluated = coherenceScore !== null;
  const coherenceLabel = scoreWithheldByAlert ? SCORE_UNAVAILABLE_LABEL : NOT_EVALUATED_LABEL;
  const documentCount = numberValue(dashboard.document_count);
  const subScores = objectValue((dashboard as DashboardScoreSource).sub_scores);
  const budgetScore =
    typeof subScores['BUDGET'] === 'number' ? subScores['BUDGET'] : null;
  const budgetValue = budgetScore === null ? '—' : String(budgetScore);
  const budgetTitle =
    budgetScore === null ? 'Requiere un documento de presupuesto' : undefined;

  const openAlertCount = alertsUnavailable
    ? Number(dashboard.alert_count ?? 0)
    : openAlerts.length;

  const recentAlerts = openAlerts.filter((alert: AlertResponse) => !isSystemGatingAlert(alert)).slice(0, 3).map((alert: AlertResponse) => {
    const severity = alertSeverityPresentation({
      severity: alert.severity,
      severityStatus: alert.severity_status,
      severityProposed: alert.severity_proposed,
    });
    return {
      id: alert.id,
      severity: severity.level,
      severityLabel: severity.label,
      title: alert.message.split(' — ')[0],
    };
  });

  // Alerts are produced by evaluation: without one, "0 open alerts" is absence of evaluation, not absence of risk.
  const alertsNotEvaluated = !coherenceEvaluated && !scoreWithheldByAlert && openAlertCount === 0;

  const statCards = [
    {
      label: 'Índice de coherencia',
      value: coherenceEvaluated ? String(coherenceScore) : coherenceLabel,
      icon: Gauge,
      color: 'text-primary',
    },
    {
      label: 'Alertas abiertas',
      value: alertsNotEvaluated ? NOT_EVALUATED_LABEL : String(openAlertCount),
      icon: AlertTriangle,
      color: 'text-warning',
    },
    { label: 'Documentos', value: String(documentCount), icon: FileText, color: 'text-chart-quality' },
    { label: 'Coherencia del presupuesto', value: budgetValue, title: budgetTitle, icon: DollarSign, color: 'text-chart-budget' },
  ];

  return (
    <div className="space-y-5">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {statCards.map((stat) => {
          const Icon = stat.icon;
          return (
            <Card key={stat.label} className="card-interactive">
              <CardContent className="flex items-center gap-4 p-4">
                <div className="flex h-10 w-10 items-center justify-center rounded-md bg-muted">
                  <Icon className={`h-5 w-5 ${stat.color}`} strokeWidth={1.5} />
                </div>
                <div>
                  <p className="text-xs font-medium text-muted-foreground">{stat.label}</p>
                  <p
                    className={`font-mono font-bold ${stat.value === NOT_EVALUATED_LABEL || stat.value === SCORE_UNAVAILABLE_LABEL ? 'text-base text-muted-foreground' : 'text-2xl'}`}
                    title={stat.title}
                  >
                    {stat.value}
                  </p>
                </div>
              </CardContent>
            </Card>
          );
        })}
      </div>

      <TripletChecklist documents={documents} selective={selective} pendingDecisions={pendingDecisions} compact />

      <ExposurePanel summary={dashboard} />

      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm font-semibold">Resumen del proyecto</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm text-muted-foreground">
            {project?.status ? (
              <div className="flex justify-between">
                <span>Estado</span>
                <Badge variant="default">{statusLabelEs(project.status)}</Badge>
              </div>
            ) : null}
            <div className="flex justify-between">
              <span>Coherencia del presupuesto</span>
              <span
                className="font-mono font-medium text-foreground"
                title={budgetTitle}
              >
                {budgetValue}
              </span>
            </div>
            {budgetScore === null ? null : (
              <Progress value={budgetScore} className="h-1.5" />
            )}
            <div className="flex justify-between">
              <span>Índice de coherencia</span>
              <span className="font-mono font-medium text-foreground" data-testid="overview-coherence-score">
                {coherenceEvaluated ? coherenceScore : coherenceLabel}
              </span>
            </div>
            {coherenceEvaluated ? <Progress value={coherenceScore} className="h-1.5" /> : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-3">
            <div className="flex items-center justify-between">
              <CardTitle className="text-sm font-semibold">Alertas recientes</CardTitle>
              <Link
                href={`/projects/${id}/alerts`}
                className="flex items-center gap-1 text-xs font-medium text-primary hover:underline"
              >
                Ver todas <ArrowRight className="h-3 w-3" />
              </Link>
            </div>
          </CardHeader>
          <CardContent className="space-y-2">
            {alertsUnavailable ? (
              <p className="text-sm text-muted-foreground">
                Las alertas recientes no están disponibles en este momento.
              </p>
            ) : null}
            {recentAlerts.map((alert) => (
              <div
                key={alert.id}
                className="flex items-center gap-3 rounded-md border p-2.5 text-sm"
              >
                <div
                  className={`h-2 w-2 shrink-0 rounded-full ${alertDotClass(
                    alert.severity,
                  )}`}
                />
                <span className="flex-1 text-sm">{alert.title}</span>
                <Badge
                  variant={alertBadgeVariant(alert.severity)}
                  className="text-[10px]"
                >
                  {alert.severityLabel}
                </Badge>
              </div>
            ))}
            {!alertsUnavailable && recentAlerts.length === 0 ? (
              alertsNotEvaluated ? (
                <p className="text-sm text-muted-foreground" data-testid="overview-alerts-not-evaluated">
                  {ALERTS_NOT_EVALUATED_MESSAGE}
                </p>
              ) : (
                <p className="text-sm text-muted-foreground">No hay alertas abiertas</p>
              )
            ) : null}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}


const EXPOSURE_EXPLANATION =
  'Exposición: cuánto riesgo contractual se ha identificado con la información disponible. ' +
  'Validada = confirmados + aceptados por C2Pro; Proyectada = si se aprueba lo pendiente.';

/**
 * B1 Resumen: the Project Exposure Index needs only the contract. Coherence (contract vs budget vs schedule)
 * is a separate signal and stays on its own not-ready card; nothing here reads or implies a Coherence score.
 */
function ExposureBlock({ id }: Readonly<{ id: string }>) {
  const { data: dashboard } = useGetCoherenceDashboardApiCoherenceDashboardProjectIdGet(id);
  if (!dashboard) return null;
  return (
    <section aria-label="Exposición del proyecto" className="space-y-2" data-testid="overview-exposure">
      <p className="text-sm text-muted-foreground" data-testid="exposure-explainer">{EXPOSURE_EXPLANATION}</p>
      <ExposurePanel summary={dashboard} />
    </section>
  );
}

/** Compact B1 line: which of the three documents is in. Coherence needs all three; the link explains why. */
function DocumentsLine({ id }: Readonly<{ id: string }>) {
  const { documents } = useProjectDocuments(id);
  const checklist = deriveTripletChecklist(documents, { selective: true });
  // A B1 run exists, so the contract was analysed whatever the legacy polling status of its document says.
  const text = (state: string, type: string) =>
    type === 'contract' && state !== 'missing' ? 'listo'
      : state === 'ready' || state === 'analyzed' ? 'listo'
      : state === 'processing' || state === 'awaiting_approval' ? 'en proceso' : 'no subido';
  return (
    <p className="text-sm text-muted-foreground" data-testid="overview-documents-line">
      Documentos: {checklist.slots.map((slot) => `${slot.label.toLowerCase()} ${text(slot.state, slot.type)}`).join(' · ')}
      {' · '}
      <Link className="font-medium text-primary underline-offset-4 hover:underline" href={`/projects/${id}/coherence`}>
        Ver coherencia
      </Link>
    </p>
  );
}

/**
 * The Resumen is the review report of the contract analysis. For a B1 run that is all: the report, the control
 * summary and one line with the documents. The legacy project indicators only show for non-B1 projects.
 */
export default function ProjectOverviewPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const [documentId, setDocumentId] = useState<string | null>(null);
  const { report, isLoading, error, noAnalysis, documents = [], needsDocumentChoice = false } =
    usePilotFindings(id, { documentId });
  const { data: project } = useProject(id);
  const run = useSelectiveRun(id);
  const b1 = run.selective || Boolean(report?.selective) || needsDocumentChoice;

  return (
    <div className="space-y-8">
      <DocumentSelector documents={documents} value={documentId} onChange={setDocumentId} required={needsDocumentChoice} />
      <ReviewReport projectId={id} report={report} isLoading={isLoading} error={error} noAnalysis={noAnalysis} awaitingDocument={needsDocumentChoice} phase={(project as { phase?: unknown } | undefined)?.phase} />
      {b1 ? <><ExposureBlock id={id} /><DocumentsLine id={id} /></> : run.isLoading ? null : (
        <section aria-labelledby="project-indicators" className="space-y-3">
          <h2 id="project-indicators" className="text-lg font-semibold">Indicadores del proyecto</h2>
          <ProjectIndicators id={id} />
        </section>
      )}
    </div>
  );
}
