/**
 * Test Suite ID: TASK-1427
 * Route Coverage: canonical dashboard route standalone implementation
 */
"use client";

import { NOT_EVALUATED_LABEL, scoreOrNull } from "@/lib/evaluation-state";
import { useCallback, useEffect, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { OnboardingEntry } from "@/components/features/onboarding/OnboardingEntry";
import {
  shouldShowOnboarding,
  storeOnboardingPreference,
} from "@/components/features/onboarding/onboarding-preferences";
import { useStartSampleProjectApiV1OnboardingSampleProjectStartPost } from "@/lib/api/generated/frontend-support/frontend-support";
import {
  Loader2,
  ArrowLeft,
  BarChart3,
  AlertTriangle,
  FileText,
  Plus,
} from "lucide-react";
import type { DashboardSummary, ProjectListItem } from "@/lib/api/contracts";
import {
  getDashboardSummary,
  listProjects,
} from "@/lib/api/services/dashboard";
import { useAuthStore } from "@/stores/auth";
import { useAuth } from "@/contexts/AuthContext";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { RequestError } from "@/components/ui/RequestError";
import { friendlyError } from "@/lib/ui/user-messages";

const DashboardClient = dynamic(
  () =>
    import("@/components/coherence/DashboardClient").then(
      (mod) => mod.DashboardClient,
    ),
  {
    loading: () => (
      <div className="flex min-h-[400px] items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
        <span className="ml-3 text-muted-foreground">
          Cargando el panel interactivo...
        </span>
      </div>
    ),
  },
);

export default function AppDashboardPage() {
  const router = useRouter();
  const { isLoading: authLoading } = useAuth();
  const token = useAuthStore((state) => state.token);
  const [projects, setProjects] = useState<ProjectListItem[]>([]);
  const [summaries, setSummaries] = useState<Record<string, DashboardSummary>>(
    {},
  );
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(
    null,
  );
  const [loadError, setLoadError] = useState<unknown>(null);
  const [isLoading, setIsLoading] = useState(false);

  const searchParams = useSearchParams();
  const onboardingFail = searchParams?.get("onboardingFail") === "1";

  const [onboardingState, setOnboardingState] = useState<"idle" | "failed">("idle");
  const [onboardingError, setOnboardingError] = useState<string | undefined>(undefined);
  const [showOnboarding, setShowOnboarding] = useState(false);

  useEffect(() => {
    setShowOnboarding(shouldShowOnboarding());
  }, []);

  useEffect(() => {
    if (onboardingFail) {
      setOnboardingState("failed");
      setOnboardingError("El aprovisionamiento ha tardado demasiado");
    }
  }, [onboardingFail]);

  const startSampleProjectMutation = useStartSampleProjectApiV1OnboardingSampleProjectStartPost();

  const handleStartSampleProject = async () => {
    setOnboardingState("idle");
    setOnboardingError(undefined);
    try {
      const response = await startSampleProjectMutation.mutateAsync();
      if (response && response.projectId) {
        router.push(`/projects/${response.projectId}`);
      }
    } catch (error) {
      console.error("Failed to start sample project:", error);
      setOnboardingState("failed");
      setOnboardingError(
        friendlyError(error, "No se pudo preparar el proyecto de ejemplo"),
      );
    }
  };

  const handleDismissOnboarding = () => {
    storeOnboardingPreference({ dismissed: true, resumeLater: false });
    setShowOnboarding(false);
  };
  const loadDashboard = useCallback(async (active: boolean) => {
    setIsLoading(true);
    setLoadError(null);

    try {
      const fetchedProjects = await listProjects();

      if (fetchedProjects.length === 0) {
        if (active) {
          setProjects([]);
          setSummaries({});
        }
        return;
      }

      if (!active) return;
      setProjects(fetchedProjects);

      // Fetch summaries for all projects in parallel
      const summariesMap: Record<string, DashboardSummary> = {};
      await Promise.all(
        fetchedProjects.map(async (p) => {
          try {
            const summary = await getDashboardSummary(p.id);
            summariesMap[p.id] = summary;
          } catch (e) {
            console.error(`Failed to load summary for project ${p.id}`, e);
          }
        }),
      );

      if (!active) return;
      setSummaries(summariesMap);
    } catch (error) {
      if (!active) return;
      setLoadError(error);
    } finally {
      if (active) {
        setIsLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!token) {
      setProjects([]);
      setSummaries({});
      setLoadError(null);
      setIsLoading(false);
      return;
    }

    let active = true;
    loadDashboard(active).catch(() => {
      if (active) {
        setLoadError(new Error("dashboard load failed"));
        setIsLoading(false);
      }
    });

    return () => {
      active = false;
    };
  }, [token, loadDashboard]);

  const handleBackToOverview = useCallback(() => {
    setSelectedProjectId(null);
  }, []);

  if (authLoading || !token) {
    return (
      <div className="flex min-h-[200px] items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        <span className="ml-2 text-sm text-muted-foreground">
          Comprobando la sesión...
        </span>
      </div>
    );
  }

  if (isLoading) {
    return (
      <div className="flex min-h-[200px] items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        <span className="ml-2 text-sm text-muted-foreground">
          Cargando el panel...
        </span>
      </div>
    );
  }

  if (!isLoading && projects.length === 0 && !loadError) {
    if (showOnboarding) {
      return (
        <div className="flex min-h-[400px] flex-col items-center justify-center space-y-6 py-12 max-w-lg mx-auto">
          <OnboardingEntry
            onStartSampleProject={handleStartSampleProject}
            onCreateProject={() => router.push("/projects?create=1")}
            initialState={onboardingState}
            errorMessage={onboardingError}
          />
          <Button variant="ghost" size="sm" onClick={handleDismissOnboarding} className="text-muted-foreground hover:text-foreground">
            Descartar la bienvenida
          </Button>
        </div>
      );
    }

    return (
      <div className="flex min-h-[400px] flex-col items-center justify-center space-y-4 text-center">
        <div className="flex h-16 w-16 items-center justify-center rounded-full bg-muted">
          <BarChart3 className="h-8 w-8 text-muted-foreground" />
        </div>
        <div className="space-y-1">
          <h2 className="text-xl font-semibold text-foreground">
            Aún no hay proyectos
          </h2>
          <p className="max-w-md text-sm text-muted-foreground">
            Crea tu primer proyecto para empezar a analizar contratos,
            cronogramas y presupuestos con el score de coherencia.
          </p>
        </div>
        <Button asChild>
          <Link href="/projects">
            <Plus className="mr-2 h-4 w-4" />
            Crear proyecto
          </Link>
        </Button>
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="space-y-5">
        <h1 className="text-[22px] font-semibold text-foreground">
          Panel de coherencia
        </h1>
        <RequestError
          error={loadError}
          fallback="No se pudieron cargar los datos del panel"
          onRetry={() => void loadDashboard(true)}
        />
      </div>
    );
  }

  // Drill-down view
  if (selectedProjectId) {
    const project = projects.find((p) => p.id === selectedProjectId);
    const data = summaries[selectedProjectId];

    if (!project || !data) {
      return (
        <div className="space-y-5">
          <Button
            variant="ghost"
            onClick={handleBackToOverview}
            className="-ml-2"
          >
            <ArrowLeft className="mr-2 h-4 w-4" />
            Volver al resumen
          </Button>
          <div className="rounded-md border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">
            No hay datos disponibles para este proyecto.
          </div>
        </div>
      );
    }

    return (
      <div className="space-y-5">
        <Button
          variant="ghost"
          onClick={handleBackToOverview}
          className="-ml-2 mb-2 text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="mr-2 h-4 w-4" />
          Volver al resumen
        </Button>
        <DashboardClient data={data} projectName={project.name} />
      </div>
    );
  }

  // Overview view
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="text-[22px] font-semibold text-foreground">
            Resumen de la cartera
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Coherencia y distribución de alertas entre proyectos.
          </p>
        </div>
        <Button asChild variant="outline" className="w-fit">
          <Link href="/projects">
            <ArrowLeft className="mr-2 h-4 w-4" />
            Volver a Proyectos
          </Link>
        </Button>
      </div>

      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
        {projects.map((project) => {
          const summary = summaries[project.id];
          const score = scoreOrNull(summary?.coherence_score);
          const alerts = summary?.alert_count ?? 0;
          const alertsNotEvaluated = score === null && alerts === 0;
          const docs = summary?.document_count ?? 0;

          return (
            <Card
              key={project.id}
              className="cursor-pointer transition-all hover:border-primary/50 hover:shadow-sm"
              onClick={() => setSelectedProjectId(project.id)}
            >
              <CardHeader className="pb-3">
                <CardTitle className="text-base font-medium leading-tight">
                  {project.name}
                </CardTitle>
              </CardHeader>
              <CardContent>
                <div className="grid grid-cols-3 gap-2 text-center">
                  <div className="space-y-1 rounded-md bg-muted/50 p-2">
                    <BarChart3 className="mx-auto h-4 w-4 text-primary" />
                    <div className={score === null ? "text-xs font-semibold text-muted-foreground" : "text-xl font-bold"}>
                      {score === null ? NOT_EVALUATED_LABEL : score}
                    </div>
                    <div className="text-[10px] uppercase tracking-wider text-muted-foreground">
                      Score
                    </div>
                  </div>
                  <div className="space-y-1 rounded-md bg-muted/50 p-2">
                    <AlertTriangle
                      className={`mx-auto h-4 w-4 ${alerts > 0 ? "text-warning" : "text-muted-foreground"}`}
                    />
                    <div className={alertsNotEvaluated ? "text-xs font-semibold text-muted-foreground" : "text-xl font-bold"}>
                      {alertsNotEvaluated ? NOT_EVALUATED_LABEL : alerts}
                    </div>
                    <div className="text-[10px] uppercase tracking-wider text-muted-foreground">
                      Alertas
                    </div>
                  </div>
                  <div className="space-y-1 rounded-md bg-muted/50 p-2">
                    <FileText className="mx-auto h-4 w-4 text-chart-quality" />
                    <div className="text-xl font-bold">{docs}</div>
                    <div className="text-[10px] uppercase tracking-wider text-muted-foreground">
                      Docs
                    </div>
                  </div>
                </div>
                <div className="mt-4 flex items-center justify-between text-xs text-muted-foreground">
                  <span>Pulsa para ver el detalle</span>
                  <span className="text-primary group-hover:underline">
                    Ver detalle &rarr;
                  </span>
                </div>
              </CardContent>
            </Card>
          );
        })}
      </div>
    </div>
  );
}
