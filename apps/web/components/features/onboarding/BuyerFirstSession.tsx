/**
 * Test Suite ID: JAN-FS-02
 * Roadmap Reference: primera sesión guiada del comprador (criterio de enero).
 *
 * La guía de la primera sesión: qué ve un comprador que entra por primera vez a un proyecto y qué
 * le toca hacer después. Vive en la cabecera del proyecto para que siga al comprador de Documentos
 * a Revisión y a Compras sin que tenga que recordar dónde estaba.
 *
 * No inventa estado: cada paso se da por hecho con lo que el producto ya sabe del proyecto
 * (documentos analizados, decisiones pendientes, WBS aprobada y paquetes registrados). Si un dato no
 * se ha podido leer, el paso no se da por hecho.
 */
"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useAuth } from "@clerk/nextjs";
import { useQuery } from "@tanstack/react-query";
import { Check, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useProjectDocuments } from "@/hooks/useProjectDocuments";
import { useWBSTree } from "@/hooks/useWBSTree";
import { useSelectiveRun } from "@/lib/pilot-review/use-selective-run";
import { deriveTripletChecklist } from "@/components/features/documents/TripletChecklist";
import { readProcurementPlanApiV1ProjectsProjectIdProcurementPlanGet } from "@/lib/api/generated/procurement-plan/procurement-plan";
import { deriveFirstSession, type FirstSessionAlertsState } from "./first-session";
import { cn } from "@/lib/utils";

export function firstSessionStorageKey(projectId: string): string {
  return `c2pro:primera-sesion:oculta:${projectId}`;
}

function readDismissed(projectId: string): boolean {
  try {
    return window.localStorage.getItem(firstSessionStorageKey(projectId)) === "1";
  } catch {
    // Almacenamiento bloqueado (modo privado, política del navegador): la guía se muestra.
    return false;
  }
}

function storeDismissed(projectId: string): void {
  try {
    window.localStorage.setItem(firstSessionStorageKey(projectId), "1");
  } catch {
    // Si no se puede guardar, la guía se oculta en esta pantalla y vuelve en la siguiente.
  }
}

const INTRO_EMPTY =
  "Con el contrato, el cronograma y el presupuesto C2Pro te dice qué está en riesgo y qué hay que comprar. Son tres archivos y unos minutos.";
const INTRO_STARTED =
  "Sigue por donde lo dejaste. Cada paso se marca solo cuando está hecho de verdad.";

export function BuyerFirstSession({ projectId }: { projectId: string }) {
  const { documents, hasData } = useProjectDocuments(projectId);
  const { selective, pendingDecisions, isLoading: alertsLoading, isError: alertsFailed } = useSelectiveRun(projectId);
  const { isLoaded, userId, orgId } = useAuth();

  const documentsReady = useMemo(
    () => deriveTripletChecklist(documents, { selective }).complete,
    [documents, selective],
  );

  // La estructura y el plan solo se leen cuando llegan: en un proyecto vacío no hay nada que pedir.
  const wbs = useWBSTree({ projectId, enabled: Boolean(hasData && documentsReady) });
  const wbsApproved = wbs.authority ? wbs.authority.approved === true : null;

  const planQuery = useQuery({
    // Misma clave que el plan de compras: la guía y la página comparten la lectura.
    queryKey: ["procurement-plan", orgId ?? null, userId ?? null, projectId],
    enabled: Boolean(isLoaded && userId && hasData && documentsReady && wbsApproved),
    queryFn: ({ signal }) =>
      readProcurementPlanApiV1ProjectsProjectIdProcurementPlanGet(projectId, signal),
    retry: false,
  });

  // Mientras la lectura de alertas no llega, o si falla, la guía no puede dar un contrato ya
  // analizado por «sin subir»: lo que sabe es que está leído y que aún no se ha acreditado que no
  // quede nada por decidir.
  const alertsState: FirstSessionAlertsState = alertsFailed ? "error" : alertsLoading ? "loading" : "ready";

  const session = useMemo(
    () =>
      deriveFirstSession({
        projectId,
        documents,
        selective,
        pendingDecisions,
        wbsApproved,
        packageCount: planQuery.data ? planQuery.data.packages.length : null,
        alertsState,
      }),
    [projectId, documents, selective, pendingDecisions, wbsApproved, planQuery.data, alertsState],
  );

  const [dismissed, setDismissed] = useState(false);
  useEffect(() => {
    setDismissed(readDismissed(projectId));
  }, [projectId]);

  const dismiss = () => {
    storeDismissed(projectId);
    setDismissed(true);
  };

  // Mientras se lee la lista de documentos no se enseña nada: una guía que aparece y desaparece
  // confunde más de lo que ayuda.
  if (!hasData || dismissed) return null;

  const dismissButton = (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      className="shrink-0"
      aria-label="Ocultar la guía"
      title="Ocultar la guía"
      onClick={dismiss}
      data-testid="first-session-dismiss"
    >
      <X className="size-4" aria-hidden="true" />
    </Button>
  );

  if (session.complete) {
    return (
      <section
        className="rounded-lg border bg-card p-4"
        aria-labelledby="first-session-completed-title"
        data-testid="first-session-completed"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <h2 id="first-session-completed-title" className="text-base font-semibold">
              Primera sesión completada
            </h2>
            <p className="text-sm text-muted-foreground">
              Ya tienes el diagnóstico y el plan de compras. A partir de aquí, mira Alertas para lo
              que vence y el plan antes de lanzar cada compra.
            </p>
            <Button asChild size="sm" variant="outline" className="mt-2 min-h-11">
              <Link href={`/projects/${encodeURIComponent(projectId)}/procurement-plan`}>
                Ver el plan de compras
              </Link>
            </Button>
          </div>
          {dismissButton}
        </div>
      </section>
    );
  }

  const currentIndex = session.steps.findIndex((step) => step.state === "now");

  return (
    <section
      className="rounded-lg border bg-card p-4"
      aria-labelledby="first-session-title"
      data-testid="buyer-first-session"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <h2 id="first-session-title" className="text-base font-semibold">
            {session.started ? "Tu primera sesión" : "Empieza por el contrato"}
          </h2>
          <p className="text-sm text-muted-foreground">
            {session.started ? INTRO_STARTED : INTRO_EMPTY}
          </p>
        </div>
        {dismissButton}
      </div>

      <div className="mt-3 flex items-center gap-3">
        <p className="shrink-0 text-xs font-medium text-muted-foreground" data-testid="first-session-progress">
          {currentIndex >= 0
            ? `Paso ${currentIndex + 1} de ${session.total}`
            : `${session.doneCount} de ${session.total} pasos`}
        </p>
        <div
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={session.total}
          aria-valuenow={session.doneCount}
          aria-label="Pasos hechos de la primera sesión"
          className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-muted"
        >
          <div
            className="h-full rounded-full bg-primary transition-all"
            style={{ width: `${Math.round((session.doneCount / session.total) * 100)}%` }}
          />
        </div>
      </div>

      <ol className="mt-3 grid gap-2 lg:grid-cols-2" data-testid="first-session-steps">
        {session.steps.map((step, index) => (
          <li
            key={step.key}
            data-testid={`first-session-step-${step.key}`}
            data-state={step.state}
            aria-current={step.state === "now" ? "step" : undefined}
            className={cn(
              "flex gap-3 rounded-md border p-3",
              step.state === "now" ? "border-primary/40 bg-primary/5" : "border-border/60",
            )}
          >
            <span
              aria-hidden="true"
              className={cn(
                "mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold",
                step.state === "done"
                  ? "bg-primary text-primary-foreground"
                  : step.state === "now"
                    ? "border border-primary text-primary"
                    : "border border-border text-muted-foreground",
              )}
            >
              {step.state === "done" ? <Check className="size-3.5" /> : index + 1}
            </span>
            <div className="min-w-0 space-y-1">
              <p className="text-sm font-medium">
                {step.title}
                {step.state === "done" ? (
                  <span className="ml-2 text-xs font-normal text-muted-foreground">Hecho</span>
                ) : null}
              </p>
              <p className="text-sm text-muted-foreground">{step.description}</p>
              {step.hint && step.state !== "done" ? (
                <p className="text-xs text-muted-foreground">{step.hint}</p>
              ) : null}
              {step.state === "now" ? (
                <Button asChild size="sm" className="mt-1 min-h-11">
                  <Link
                    href={step.href}
                    data-testid={`first-session-action-${step.key}`}
                  >
                    {step.actionLabel}
                  </Link>
                </Button>
              ) : null}
            </div>
          </li>
        ))}
      </ol>

      <p className="mt-3 text-xs text-muted-foreground">
        Puedes cerrar esta guía y volver cuando quieras: lo que subas se queda guardado.
      </p>
    </section>
  );
}
