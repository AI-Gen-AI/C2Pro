/**
 * Test Suite ID: TASK-FRT-188
 * Printable Audit Report export view.
 */
"use client";

import { Download, Printer } from "lucide-react";
import { CategoryV2Panel } from "@/components/coherence/CategoryV2Panel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { AuditReportPayload, ReportAlert } from "./report-data";
import { alertStatusLabelEs, severityLabelEs, statusLabelEs } from "@/lib/ui/user-messages";
import { categoryLabelEs, documentTypeLabel } from "@/lib/ui/project-labels";

type AuditReportViewProps = {
  payload: AuditReportPayload;
  includeOpenFindings: boolean;
  includeRejectedFindings: boolean;
  onIncludeOpenFindingsChange: (checked: boolean) => void;
  onIncludeRejectedFindingsChange: (checked: boolean) => void;
  onDownloadJson: () => void;
  onPrint: () => void;
};

export function AuditReportView({
  payload,
  includeOpenFindings,
  includeRejectedFindings,
  onIncludeOpenFindingsChange,
  onIncludeRejectedFindingsChange,
  onDownloadJson,
  onPrint,
}: AuditReportViewProps) {
  const visibleAlerts = [
    ...(includeOpenFindings ? payload.alertGroups.open : []),
    ...payload.alertGroups.approved,
    ...(includeRejectedFindings ? payload.alertGroups.rejected : []),
  ];

  return (
    <div className="mx-auto max-w-5xl space-y-6 print:max-w-none print:space-y-4">
      <style>{printStyles}</style>

      <div className="flex flex-wrap items-start justify-between gap-4 print:hidden">
        <div>
          <h1 className="text-2xl font-semibold">Informe de auditoría</h1>
          <p className="text-sm text-muted-foreground">
            Para obtener el PDF de esta versión del informe, imprime desde el navegador.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={onDownloadJson}>
            <Download className="mr-2 h-4 w-4" />
            Descargar JSON
          </Button>
          <Button onClick={onPrint}>
            <Printer className="mr-2 h-4 w-4" />
            Exportar informe
          </Button>
        </div>
      </div>

      <section className="report-sheet space-y-6 rounded-lg border bg-card p-6 print:rounded-none print:border-0 print:p-0">
        <header className="border-b pb-4">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">
            Generado {formatDateTime(payload.generatedAt)}
          </p>
          <div className="mt-2 flex flex-wrap items-end justify-between gap-3">
            <div>
              <h2 className="text-3xl font-semibold leading-tight">
                {payload.project.name}
              </h2>
              <p className="mt-1 text-sm text-muted-foreground">
                {payload.project.code ? `Código ${payload.project.code}` : ""}
              </p>
            </div>
            {payload.project.status ? (
              <Badge variant="outline">{statusLabelEs(payload.project.status)}</Badge>
            ) : null}
          </div>
        </header>

        <section className="grid gap-4 md:grid-cols-3 print:grid-cols-3">
          <MetricCard
            label="Índice de coherencia"
            value={payload.score.label}
            detail={payload.score.scoreVersion ?? "Versión del índice no disponible"}
          />
          <MetricCard
            label="Hallazgos abiertos"
            value={String(payload.alertGroups.open.length)}
            detail="Según las alertas del proyecto"
          />
          <MetricCard
            label="Registro de documentos"
            value={String(payload.documents.length)}
            detail="Documentos subidos al proyecto"
          />
        </section>

        {payload.score.reason ? (
          <p className="rounded-md bg-muted/40 p-3 text-sm">
            <span className="font-medium">Motivo del índice: </span>
            {payload.score.reason}
          </p>
        ) : null}

        <Card className="print:break-inside-avoid">
          <CardHeader>
            <CardTitle>Categorías de coherencia</CardTitle>
          </CardHeader>
          <CardContent>
            {payload.categoriesV2 ? (
              <CategoryV2Panel payload={payload.categoriesV2} />
            ) : (
              <p className="text-sm text-muted-foreground">
                El detalle de categorías con evidencia no está disponible en este informe.
              </p>
            )}
          </CardContent>
        </Card>

        <Card className="print:hidden">
          <CardHeader>
            <CardTitle>Contenido del informe</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-5 text-sm">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={includeOpenFindings}
                onChange={(event) =>
                  onIncludeOpenFindingsChange(event.currentTarget.checked)
                }
              />
              Incluir hallazgos abiertos
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={includeRejectedFindings}
                onChange={(event) =>
                  onIncludeRejectedFindingsChange(event.currentTarget.checked)
                }
              />
              Incluir hallazgos rechazados
            </label>
          </CardContent>
        </Card>

        <Card className="print:break-inside-avoid">
          <CardHeader>
            <CardTitle>Hallazgos</CardTitle>
          </CardHeader>
          <CardContent>
            {visibleAlerts.length > 0 ? (
              <div className="space-y-3">
                {visibleAlerts.map((alert) => (
                  <FindingRow key={alert.id} alert={alert} />
                ))}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">
                No hay hallazgos seleccionados para este informe.
              </p>
            )}
          </CardContent>
        </Card>

        <Card className="print:break-inside-avoid">
          <CardHeader>
            <CardTitle>Registro de documentos</CardTitle>
          </CardHeader>
          <CardContent>
            {payload.documents.length > 0 ? (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b text-xs uppercase text-muted-foreground">
                    <tr>
                      <th className="py-2 pr-3 font-medium">Archivo</th>
                      <th className="py-2 pr-3 font-medium">Tipo</th>
                      <th className="py-2 pr-3 font-medium">Subido</th>
                      <th className="py-2 pr-3 font-medium">Estado</th>
                    </tr>
                  </thead>
                  <tbody>
                    {payload.documents.map((document) => (
                      <tr key={document.id} className="border-b last:border-b-0">
                        <td className="py-2 pr-3">{document.name}</td>
                        <td className="py-2 pr-3">{documentTypeLabel(document.type)}</td>
                        <td className="py-2 pr-3">
                          {document.uploadedAt
                            ? formatDateTime(document.uploadedAt)
                            : "Fecha de subida no disponible"}
                        </td>
                        <td className="py-2 pr-3">
                          {document.status ? statusLabelEs(document.status) : "Estado no disponible"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">
                No hay documentos del proyecto disponibles para este informe.
              </p>
            )}
          </CardContent>
        </Card>

        <Card className="print:break-inside-avoid">
          <CardHeader>
            <CardTitle>Decisiones de revisión</CardTitle>
          </CardHeader>
          <CardContent>
            {payload.reviewDecisions.length > 0 ? (
              <div className="space-y-3">
                {payload.reviewDecisions.map((decision) => (
                  <div key={decision.id} className="rounded-md border p-3 text-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="outline">{statusLabelEs(decision.status)}</Badge>
                      <span>{decision.reviewer}</span>
                      <span className="text-muted-foreground">
                        {formatDateTime(decision.reviewedAt)}
                      </span>
                    </div>
                    {decision.summary ? (
                      <p className="mt-2 text-muted-foreground">{decision.summary}</p>
                    ) : null}
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">
                {payload.reviewDecisionSource === "project_scoped"
                  ? "No hay decisiones de revisión completadas en este proyecto."
                  : "Las decisiones de revisión requieren una cola propia del proyecto; la aplicación actual no la ofrece para este informe."}
              </p>
            )}
          </CardContent>
        </Card>
      </section>
    </div>
  );
}

function MetricCard({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail: string;
}) {
  return (
    <div className="rounded-md border bg-background p-4 print:break-inside-avoid">
      <p className="text-xs uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className="mt-2 text-2xl font-semibold">{value}</p>
      <p className="mt-1 text-xs text-muted-foreground">{detail}</p>
    </div>
  );
}

function FindingRow({ alert }: { alert: ReportAlert }) {
  return (
    <article className="rounded-md border p-3 text-sm print:break-inside-avoid">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="outline">{alertStatusLabelEs(alert.status)}</Badge>
        <Badge variant="secondary">{severityLabelEs(alert.severity)}</Badge>
        <span className="font-medium">{categoryLabelEs(alert.category)}</span>
        <span className="text-muted-foreground">{formatDateTime(alert.createdAt)}</span>
      </div>
      <p className="mt-2">{alert.message}</p>
      {alert.evidenceReferences.length > 0 ? (
        <p className="mt-2 text-xs text-muted-foreground">
          Evidencia: {alert.evidenceReferences.join(" · ")}
        </p>
      ) : null}
      {alert.reviewedBy ? (
        <p className="mt-2 text-xs text-muted-foreground">
          Revisado por {alert.reviewedBy}
          {alert.reviewedAt ? ` el ${formatDateTime(alert.reviewedAt)}` : ""}
        </p>
      ) : null}
    </article>
  );
}

function formatDateTime(value: string) {
  return new Intl.DateTimeFormat("es-ES", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

const printStyles = `
@media print {
  @page {
    size: A4;
    margin: 16mm;
  }

  html, body {
    background: white !important;
  }

  body * {
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }

  .report-sheet {
    box-shadow: none !important;
  }
}
`;
