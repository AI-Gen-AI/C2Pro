/**
 * Test Suite ID: TASK-1486
 * Route Coverage: nested project settings route uses backend project update flow
 */
"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { useProject } from "@/hooks/useProject";
import { useUpdateProject } from "@/hooks/useUpdateProject";
import { ProjectPhase } from "@/lib/api/generated/models/projectPhase";

/** "Fase del proyecto": contractual/commercial phase, independent of the lifecycle status. */
const PHASE_OPTIONS: ReadonlyArray<{ value: ProjectPhase; label: string }> = [
  { value: ProjectPhase.OFERTA, label: "Licitación/oferta" },
  { value: ProjectPhase.NEGOCIACION, label: "Negociación pre-firma" },
  { value: ProjectPhase.FIRMADO, label: "Firmado" },
  { value: ProjectPhase.EJECUCION, label: "Ejecución" },
];

function phaseOf(value: unknown): ProjectPhase | "" {
  return PHASE_OPTIONS.some((option) => option.value === value) ? (value as ProjectPhase) : "";
}

function isConfirmedServerRejection(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const responseStatus = (error as { response?: { status?: number } }).response?.status;
  if (typeof responseStatus === "number" && responseStatus >= 400 && responseStatus < 500) {
    return true;
  }
  const directStatus = (error as { status?: number }).status;
  if (typeof directStatus === "number" && directStatus >= 400 && directStatus < 500) {
    return true;
  }
  return false;
}

/** 409: otra persona guardó antes; la versión con la que se hidrató ya no es la del servidor. */
function versionFrom(value: unknown): number | undefined {
  if (!value || typeof value !== "object") return undefined;
  const version = (value as { version?: unknown }).version;
  return typeof version === "number" ? version : undefined;
}

function isVersionConflict(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const status =
    (error as { response?: { status?: number } }).response?.status ??
    (error as { status?: number }).status;
  return status === 409;
}

type ProjectSettingsDraft = {
  name: string;
  code: string;
  description: string;
  project_type: string;
  status: string;
  estimated_budget: string;
  currency: string;
  /** "" = Sin indicar. */
  phase: ProjectPhase | "";
};

const EMPTY_DRAFT: ProjectSettingsDraft = {
  name: "",
  code: "",
  description: "",
  project_type: "",
  status: "",
  estimated_budget: "",
  currency: "",
  phase: "",
};

export default function ProjectSettingsPage() {
  const params = useParams<{ id: string }>();
  const projectId = params.id;
  const { data: project, refetch } = useProject(projectId);
  const { mutateAsync: updateProject, isPending, error } = useUpdateProject();
  const [draft, setDraft] = useState<ProjectSettingsDraft>(EMPTY_DRAFT);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  // El formulario se marca sucio al primer cambio: una recarga en segundo plano no puede
  // pisar lo que la persona está escribiendo.
  const [dirty, setDirty] = useState(false);
  const dirtyRef = useRef(false);
  // Hasta que el proyecto no está hidratado el formulario está deshabilitado: escribir sobre el
  // borrador vacío y guardarlo borraría los datos del proyecto.
  const [hydrated, setHydrated] = useState(false);
  // La versión con la que se hidrató el formulario, congelada: `expected_version` no puede
  // cambiar por una recarga en segundo plano mientras la persona edita.
  const versionRef = useRef<number | null>(null);
  const draftRef = useRef<ProjectSettingsDraft>(EMPTY_DRAFT);

  useEffect(() => {
    if (!project || dirtyRef.current) {
      return;
    }

    const incomingVersion =
      typeof (project as { version?: unknown }).version === "number"
        ? (project as { version: number }).version
        : 1;
    // Una lectura del servidor con los mismos datos llega como objeto nuevo y con la misma
    // versión: si ya está hidratado con esa versión no se vuelve a hidratar. Sin esta guarda,
    // cada render produce un borrador nuevo, el efecto vuelve a correr y la pantalla no termina
    // de asentarse nunca.
    if (hydrated && versionRef.current === incomingVersion) {
      return;
    }

    const hydratedDraft: ProjectSettingsDraft = {
      name: project.name ?? "",
      code: project.code ?? "",
      description: project.description ?? "",
      project_type: project.project_type ?? "",
      status: project.status ?? "",
      estimated_budget:
        typeof project.estimated_budget === "number"
          ? String(project.estimated_budget)
          : "",
      currency: project.currency ?? "",
      phase: phaseOf((project as { phase?: unknown }).phase),
    };
    draftRef.current = hydratedDraft;
    setDraft(hydratedDraft);
    versionRef.current = incomingVersion;
    setHydrated(true);
  }, [project, hydrated]);

  function updateDraft(patch: Partial<ProjectSettingsDraft>) {
    // La marca vive también en una ref para que el efecto no se reejecute al limpiarla
    // (si dependiera de `dirty`, al guardar volvería a pisar el borrador).
    dirtyRef.current = true;
    setDirty(true);
    // Guardar y seguir escribiendo son dos cosas: el aviso de «guardado» ya no es cierto en
    // cuanto se toca el formulario otra vez.
    setSaveMessage(null);
    setDraft((current) => {
      const next = { ...current, ...patch };
      draftRef.current = next;
      return next;
    });
  }

  const projectName = project?.name?.trim() || projectId;

  async function handleSave() {
    setSaveMessage(null);
    setSaveError(null);

    const targetPhase = draft.phase || null;
    const savedDraft = draftRef.current;

    try {
      const saved = await updateProject({
        projectId,
        data: {
          name: draft.name.trim(),
          code: draft.code.trim() || null,
          description: draft.description.trim() || null,
          project_type: draft.project_type || null,
          status: draft.status || null,
          estimated_budget: draft.estimated_budget.trim()
            ? Number(draft.estimated_budget)
            : null,
          currency: draft.currency.trim() || null,
          phase: targetPhase,
          expected_version: versionRef.current ?? 1,
        },
      });
      setSaveMessage("Ajustes guardados.");
      // La versión del formulario pasa a ser la que devolvió el guardado. Si se quedara en la
      // anterior, el guardado siguiente viajaría con una versión vieja y el servidor lo tomaría
      // por un conflicto con uno mismo.
      versionRef.current = versionFrom(saved) ?? versionRef.current;
      // Solo se limpia la marca si nadie escribió mientras se guardaba: si escribió, sus teclas
      // siguen en el borrador y el formulario sigue sucio.
      if (draftRef.current === savedDraft) {
        dirtyRef.current = false;
        setDirty(false);
      }
    } catch (saveErr) {
      if (isVersionConflict(saveErr)) {
        setSaveError(
          "El proyecto ha cambiado desde que abriste esta pantalla: otra persona guardó antes. Se ha recargado el estado del servidor; revisa los ajustes antes de volver a guardar."
        );
        // Se recarga de verdad y se toma la versión fresca, sin tocar el borrador: lo escrito se
        // queda en el formulario para que la persona decida cuándo volver a guardar.
        if (typeof refetch === "function") {
          try {
            const refetched = await refetch();
            const freshVersion = versionFrom(refetched?.data);
            if (freshVersion !== undefined) {
              versionRef.current = freshVersion;
            }
          } catch {
            // Si la recarga falla, el aviso ya está puesto y el borrador sigue intacto.
          }
        }
        return;
      }
      if (isConfirmedServerRejection(saveErr)) {
        setSaveError(
          "No se pudo guardar el proyecto: el servidor rechazó los cambios. Revisa los datos e inténtalo de nuevo."
        );
        return;
      }

      // Uncertain outcome: attempt authorized fresh refetch without treating stale data as evidence
      try {
        if (typeof refetch === "function") {
          const refetched = await refetch();
          if (refetched && refetched.isSuccess === true && !refetched.isError && refetched.data) {
            setSaveError(
              "No se pudo confirmar el guardado. Se ha consultado el estado del servidor; revisa los ajustes antes de reintentar."
            );
            return;
          }
        }
      } catch {
        // Refetch failed or threw error
      }

      // If refetch fails or returns stale/error data, keep uncertainty message
      setSaveError(
        "No se pudo confirmar si los cambios se guardaron debido a un problema de conexión. Comprueba el estado antes de reintentar."
      );
    }
  }

  return (
    <section className="space-y-6">
      <div className="space-y-2">
        <h1 className="text-3xl font-bold tracking-tight">Ajustes del proyecto</h1>
        <p className="text-sm text-muted-foreground">
          Configure {projectName} con los datos actuales del proyecto.
        </p>
      </div>

      <div className="rounded-2xl border border-border/80 bg-card/85 p-6 shadow-sm">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-sm font-semibold">Autorización de IA</h2>
            <p className="text-sm text-muted-foreground">
              Permite enviar los documentos de este proyecto al proveedor externo de IA para
              analizarlos. Se decide una vez por proyecto.
            </p>
          </div>
          <Button variant="outline" size="sm" asChild data-testid="settings-ai-consent-link">
            <Link href={`/projects/${params.id}/settings/ai-consent`}>Gestionar autorización</Link>
          </Button>
        </div>
      </div>

      <div className="rounded-2xl border border-border/80 bg-card/85 p-6 shadow-sm">
        <div className="grid gap-4 md:grid-cols-2">
          <div className="grid gap-2">
            <Label htmlFor="project-name">Nombre del proyecto</Label>
            <Input
              id="project-name"
              disabled={!hydrated}
              value={draft.name}
              onChange={(event) =>
                updateDraft({ name: event.target.value })
              }
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="project-code">Código del proyecto</Label>
            <Input
              id="project-code"
              disabled={!hydrated}
              value={draft.code}
              onChange={(event) =>
                updateDraft({ code: event.target.value })
              }
            />
          </div>
          <div className="grid gap-2 md:col-span-2">
            <Label htmlFor="project-description">Descripción</Label>
            <Textarea
              id="project-description"
              disabled={!hydrated}
              value={draft.description}
              onChange={(event) =>
                updateDraft({ description: event.target.value })
              }
              rows={4}
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="project-type">Tipo de proyecto</Label>
            <Input
              id="project-type"
              disabled={!hydrated}
              value={draft.project_type}
              onChange={(event) =>
                updateDraft({ project_type: event.target.value })
              }
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="project-status">Estado</Label>
            <Select
              value={draft.status}
              onValueChange={(value) =>
                updateDraft({ status: value })
              }
            >
              <SelectTrigger id="project-status" disabled={!hydrated}>
                <SelectValue placeholder="Selecciona un estado" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="draft">Borrador</SelectItem>
                <SelectItem value="active">Activo</SelectItem>
                <SelectItem value="completed">Completado</SelectItem>
                <SelectItem value="archived">Archivado</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="grid gap-2">
            <Label htmlFor="project-phase">Fase del proyecto</Label>
            <select
              id="project-phase"
              className="h-10 rounded-md border bg-background px-3 text-sm"
              disabled={!hydrated}
              value={draft.phase}
              onChange={(event) =>
                updateDraft({ phase: phaseOf(event.target.value) })
              }
            >
              <option value="">Sin indicar</option>
              {PHASE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>{option.label}</option>
              ))}
            </select>
          </div>
          <div className="grid gap-2">
            <Label htmlFor="estimated-budget">Presupuesto estimado</Label>
            <Input
              id="estimated-budget"
              disabled={!hydrated}
              inputMode="numeric"
              value={draft.estimated_budget}
              onChange={(event) =>
                updateDraft({ estimated_budget: event.target.value })
              }
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="project-currency">Moneda</Label>
            <Input
              id="project-currency"
              disabled={!hydrated}
              value={draft.currency}
              onChange={(event) =>
                updateDraft({ currency: event.target.value })
              }
            />
          </div>
        </div>

        <div className="mt-6 flex flex-wrap items-center gap-3">
          <Button
            type="button"
            className="rounded-xl shadow-sm"
            disabled={isPending || !hydrated}
            onClick={() => void handleSave()}
          >
            Guardar ajustes del proyecto
          </Button>
          {saveMessage ? (
            <p className="text-sm text-muted-foreground">{saveMessage}</p>
          ) : null}
          {dirty ? (
            <p className="text-sm text-muted-foreground" data-testid="unsaved-changes">
              Tienes cambios sin guardar en este formulario.
            </p>
          ) : null}
          {!saveMessage && (saveError || error) ? (
            <p className="text-sm text-destructive" role="alert" data-testid="project-save-error">
              {saveError ?? "No se pudo guardar el proyecto. Inténtalo de nuevo."}
            </p>
          ) : null}
        </div>
      </div>
    </section>
  );
}
