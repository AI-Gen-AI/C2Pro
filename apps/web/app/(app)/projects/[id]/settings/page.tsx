/**
 * Test Suite ID: TASK-1486
 * Route Coverage: nested project settings route uses backend project update flow
 */
"use client";

import { useEffect, useState } from "react";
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

  useEffect(() => {
    if (!project) {
      return;
    }

    setDraft({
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
    });
  }, [project]);

  const projectName = project?.name?.trim() || projectId;

  async function handleSave() {
    setSaveMessage(null);
    setSaveError(null);

    const targetPhase = draft.phase || null;

    try {
      await updateProject({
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
          expected_version: project?.version ?? 1,
        },
      });
      setSaveMessage("Ajustes guardados.");
    } catch (saveErr) {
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
              "No se pudo guardar el proyecto: no se pudo confirmar el guardado. Se ha actualizado la vista con el estado del servidor; revisa los ajustes antes de reintentar."
            );
            return;
          }
        }
      } catch {
        // Refetch failed or threw error
      }

      // If refetch fails or returns stale/error data, keep uncertainty message
      setSaveError(
        "No se pudo guardar el proyecto: no se pudo confirmar si los cambios se guardaron debido a un problema de conexión. Comprueba el estado antes de reintentar."
      );
    }
  }

  return (
    <section className="space-y-6">
      <div className="space-y-2">
        <h1 className="text-3xl font-bold tracking-tight">Project Settings</h1>
        <p className="text-sm text-muted-foreground">
          Configure {projectName} using the live backend project record.
        </p>
      </div>

      <div className="rounded-2xl border border-border/80 bg-card/85 p-6 shadow-sm">
        <div className="grid gap-4 md:grid-cols-2">
          <div className="grid gap-2">
            <Label htmlFor="project-name">Project Name</Label>
            <Input
              id="project-name"
              value={draft.name}
              onChange={(event) =>
                setDraft((current) => ({ ...current, name: event.target.value }))
              }
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="project-code">Project Code</Label>
            <Input
              id="project-code"
              value={draft.code}
              onChange={(event) =>
                setDraft((current) => ({ ...current, code: event.target.value }))
              }
            />
          </div>
          <div className="grid gap-2 md:col-span-2">
            <Label htmlFor="project-description">Description</Label>
            <Textarea
              id="project-description"
              value={draft.description}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  description: event.target.value,
                }))
              }
              rows={4}
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="project-type">Project Type</Label>
            <Input
              id="project-type"
              value={draft.project_type}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  project_type: event.target.value,
                }))
              }
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="project-status">Status</Label>
            <Select
              value={draft.status}
              onValueChange={(value) =>
                setDraft((current) => ({ ...current, status: value }))
              }
            >
              <SelectTrigger id="project-status">
                <SelectValue placeholder="Selecciona un estado" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="draft">Draft</SelectItem>
                <SelectItem value="active">Active</SelectItem>
                <SelectItem value="completed">Completed</SelectItem>
                <SelectItem value="archived">Archived</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="grid gap-2">
            <Label htmlFor="project-phase">Fase del proyecto</Label>
            <select
              id="project-phase"
              className="h-10 rounded-md border bg-background px-3 text-sm"
              value={draft.phase}
              onChange={(event) =>
                setDraft((current) => ({ ...current, phase: phaseOf(event.target.value) }))
              }
            >
              <option value="">Sin indicar</option>
              {PHASE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>{option.label}</option>
              ))}
            </select>
          </div>
          <div className="grid gap-2">
            <Label htmlFor="estimated-budget">Estimated Budget</Label>
            <Input
              id="estimated-budget"
              inputMode="numeric"
              value={draft.estimated_budget}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  estimated_budget: event.target.value,
                }))
              }
            />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="project-currency">Currency</Label>
            <Input
              id="project-currency"
              value={draft.currency}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  currency: event.target.value,
                }))
              }
            />
          </div>
        </div>

        <div className="mt-6 flex flex-wrap items-center gap-3">
          <Button
            type="button"
            className="rounded-xl shadow-sm"
            disabled={isPending}
            onClick={() => void handleSave()}
          >
            Save Project Settings
          </Button>
          {saveMessage ? (
            <p className="text-sm text-muted-foreground">{saveMessage}</p>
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
