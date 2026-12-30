"use client";

import { lazy, Suspense, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { useQueryClient } from "@tanstack/react-query";
import { FolderOpen, Loader2 } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  BudgetForecastView,
  type BudgetRole,
} from "@/components/features/budget/BudgetForecastView";
import { BudgetSourceDialog } from "@/components/features/budget/BudgetSourceDialog";
import { Button } from "@/components/ui/button";
import { useGetMeApiV1AuthMeGet } from "@/lib/api/generated/authentication/authentication";
import {
  useGetProjectBudgetForecastSummary,
  useSelectProjectBudgetForecastSource,
} from "@/lib/api/generated/budget/budget";
const LegacyBudgetPage = lazy(() => import("./legacy-budget"));

function ProjectBudget({
  projectId,
  scope,
  authenticated,
  initializing,
}: {
  projectId: string;
  scope: [string | null, string | null];
  authenticated: boolean;
  initializing: boolean;
}) {
  const [role, setRole] = useState<BudgetRole | null>(null);
  const [showLegacy, setShowLegacy] = useState(false);
  const [saved, setSaved] = useState(false);
  const client = useQueryClient();
  const summaryKey = ["budget-forecast-summary", ...scope, projectId];
  const summary = useGetProjectBudgetForecastSummary(projectId, {
    query: { queryKey: summaryKey, enabled: authenticated, retry: false },
  });
  const account = useGetMeApiV1AuthMeGet({
    query: {
      queryKey: ["budget-editor-permission", ...scope],
      enabled: authenticated,
      retry: false,
    },
  });
  const update = useSelectProjectBudgetForecastSource();
  const canEdit = account.data?.user.is_active && account.data.user.can_edit;
  return (
    <div className="min-w-0 space-y-5" data-testid="budget-page">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold tracking-tight">Presupuesto</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Contratado frente a previsión actualizada de coste.
          </p>
        </div>
        {authenticated && (
          <Button asChild variant="outline" className="w-fit">
            <Link href={`/projects/${encodeURIComponent(projectId)}/documents`}>
              <FolderOpen className="size-4" aria-hidden="true" /> Documentos
            </Link>
          </Button>
        )}
      </header>
      {initializing || (authenticated && summary.isPending) ? (
        <div
          role="status"
          className="flex items-center gap-2 rounded-xl border border-border bg-card p-5 text-sm text-muted-foreground"
        >
          <Loader2 aria-hidden="true" className="size-4 animate-spin" />{" "}
          Cargando presupuesto…
        </div>
      ) : !authenticated ? (
        <p className="rounded-xl border border-border bg-card p-5 text-sm">
          Inicia sesión para ver el presupuesto del proyecto.
        </p>
      ) : summary.isError && !summary.data ? (
        <div
          role="alert"
          className="space-y-3 rounded-xl border border-border bg-card p-5"
        >
          <p>No se pudo cargar el presupuesto del proyecto.</p>
          <Button variant="outline" onClick={() => void summary.refetch()}>
            Reintentar
          </Button>
        </div>
      ) : summary.data ? (
        <>
          {summary.isError && (
            <div
              role="alert"
              className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-card p-4 text-sm"
            >
              No se pudo actualizar. Se muestra la última lectura disponible.
              <Button
                variant="outline"
                size="sm"
                onClick={() => void summary.refetch()}
              >
                Reintentar
              </Button>
            </div>
          )}
          {account.isError && (
            <div
              className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground"
              role="status"
            >
              No se pudo comprobar el permiso de edición.
              <Button
                variant="outline"
                size="sm"
                onClick={() => void account.refetch()}
              >
                Comprobar de nuevo
              </Button>
            </div>
          )}
          {saved && (
            <p role="status" className="text-sm font-medium text-primary-text">
              Fuente de presupuesto actualizada.
            </p>
          )}
          <BudgetForecastView
            data={summary.data}
            projectId={projectId}
            onChoose={
              canEdit
                ? (nextRole) => {
                    setSaved(false);
                    setRole(nextRole);
                  }
                : undefined
            }
          />
        </>
      ) : null}
      {role && authenticated && canEdit && (
        <BudgetSourceDialog
          projectId={projectId}
          scope={scope}
          role={role}
          onClose={() => setRole(null)}
          onSelect={async (data) => {
            const result = await update.mutateAsync({ projectId, role, data });
            await client.cancelQueries({ queryKey: summaryKey, exact: true });
            client.setQueryData(summaryKey, result);
            setSaved(true);
          }}
        />
      )}
      {authenticated && (
        <details
          className="rounded-xl border border-border bg-card px-4 py-3"
          onToggle={(event) => setShowLegacy(event.currentTarget.open)}
        >
          <summary className="cursor-pointer text-sm font-semibold">
            Presupuesto anterior: partidas manuales y observaciones
          </summary>
          {showLegacy && (
            <div className="mt-4">
              <Suspense
                fallback={
                  <p role="status" className="text-sm text-muted-foreground">
                    Cargando presupuesto anterior…
                  </p>
                }
              >
                <LegacyBudgetPage />
              </Suspense>
            </div>
          )}
        </details>
      )}
    </div>
  );
}

export default function ProjectBudgetPage() {
  const projectId = useParams<{ id: string }>().id;
  const { isLoaded, orgId, userId } = useAuth();
  return (
    <ProjectBudget
      key={JSON.stringify([orgId, userId, projectId])}
      projectId={projectId}
      scope={[orgId ?? null, userId ?? null]}
      authenticated={Boolean(isLoaded && userId && projectId)}
      initializing={!isLoaded}
    />
  );
}
