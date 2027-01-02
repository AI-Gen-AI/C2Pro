"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { env } from "@/config/env";
import {
  useGetRecentAnalysesApiV1ObservabilityAnalysesGet,
  useGetSystemStatusApiV1ObservabilityStatusGet,
} from "@/lib/api/generated/observability/observability";

export default function ObservabilityPage() {
  const router = useRouter();

  useEffect(() => {
    if (!env.FEATURE_INTERNAL_DASHBOARDS) {
      router.replace("/dashboard");
    }
  }, [router]);

  const {
    data: systemStatus,
    isLoading: systemStatusLoading,
    error: systemStatusError,
  } = useGetSystemStatusApiV1ObservabilityStatusGet({
    query: {
      refetchInterval: 30_000,
    },
  });
  const {
    data: recentAnalyses,
    isLoading: recentAnalysesLoading,
    error: recentAnalysesError,
  } = useGetRecentAnalysesApiV1ObservabilityAnalysesGet(undefined, {
    query: {
      refetchInterval: 30_000,
    },
  });

  const isLoading = systemStatusLoading || recentAnalysesLoading;
  const error = systemStatusError ?? recentAnalysesError;

  if (!env.FEATURE_INTERNAL_DASHBOARDS) return null;

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-24 text-muted-foreground">
        Cargando los datos de observabilidad...
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex items-center justify-center py-24 text-destructive">
        {error instanceof Error ? error.message : "No se pudieron cargar los datos de observabilidad"}
      </div>
    );
  }

  const analyses = recentAnalyses?.analyses ?? [];

  return (
    <div className="mx-auto max-w-6xl space-y-8 rounded-lg border bg-card p-8 shadow-sm">
      <div className="border-b pb-3">
        <h1 className="text-3xl font-bold text-foreground">
          Panel de observabilidad
        </h1>
        <p className="mt-2 text-sm text-muted-foreground">
          Salud del backend y últimas ejecuciones de coherencia, en vivo.
        </p>
      </div>

      {systemStatus ? (
        <div className="rounded-md border bg-muted/30 p-6">
          <h2 className="mb-4 text-2xl font-semibold text-foreground">
            Estado del sistema
          </h2>
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2 text-sm text-muted-foreground">
              <p>
                <strong className="font-medium text-foreground">Estado de la API:</strong>{" "}
                <span
                  className={
                    systemStatus.api_status === "OK"
                      ? "font-bold text-green-600"
                      : "font-bold text-red-600"
                  }
                >
                  {systemStatus.api_status}
                </span>
              </p>
              <p>
                <strong className="font-medium text-foreground">
                  Estado de la base de datos:
                </strong>{" "}
                <span
                  className={
                    systemStatus.database_status === "OK"
                      ? "font-bold text-green-600"
                      : "font-bold text-red-600"
                  }
                >
                  {systemStatus.database_status}
                </span>
              </p>
            </div>
            <div className="text-sm text-muted-foreground">
              <strong className="font-medium text-foreground">Última comprobación:</strong>{" "}
              {new Date(systemStatus.timestamp).toLocaleString("es-ES")}
            </div>
          </div>
        </div>
      ) : null}

      {analyses.length > 0 ? (
        <div className="rounded-md border bg-muted/30 p-6">
          <h2 className="mb-4 text-2xl font-semibold text-foreground">
            Últimos análisis de coherencia
          </h2>
          <div className="overflow-x-auto">
            <table className="min-w-full rounded-md border bg-background">
              <thead>
                <tr className="border-b bg-muted/50 text-left text-sm uppercase tracking-wide text-muted-foreground">
                  <th className="px-6 py-3">ID del análisis</th>
                  <th className="px-6 py-3">ID del proyecto</th>
                  <th className="px-6 py-3">Estado</th>
                  <th className="px-6 py-3">Puntuación</th>
                  <th className="px-6 py-3">Alertas</th>
                  <th className="px-6 py-3">Iniciado</th>
                  <th className="px-6 py-3">Terminado</th>
                </tr>
              </thead>
              <tbody className="text-sm text-foreground">
                {analyses.map((analysis) => (
                  <tr key={analysis.id} className="border-b last:border-b-0">
                    <td className="px-6 py-3">{analysis.id}</td>
                    <td className="px-6 py-3">{analysis.project_id}</td>
                    <td className="px-6 py-3">{analysis.status}</td>
                    <td className="px-6 py-3">
                      {analysis.coherence_score ?? "Sin dato"}
                    </td>
                    <td className="px-6 py-3">{analysis.alerts_count}</td>
                    <td className="px-6 py-3">
                      {new Date(analysis.started_at).toLocaleString("es-ES")}
                    </td>
                    <td className="px-6 py-3">
                      {analysis.completed_at
                        ? new Date(analysis.completed_at).toLocaleString("es-ES")
                        : "Sin dato"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        <p className="py-8 text-center text-lg text-muted-foreground">
          Todavía no hay datos de observabilidad.
        </p>
      )}
    </div>
  );
}
