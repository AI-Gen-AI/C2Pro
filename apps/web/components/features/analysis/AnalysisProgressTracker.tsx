"use client";

import React, { useState, useEffect } from "react";
import { CheckCircle2, Circle, Loader2, AlertCircle } from "lucide-react";
import { handleAuthErrorStatus } from "@/lib/api/client";
import { getStreamProjectProcessingUrl } from "@/lib/api/analysis-stream";
import { Progress } from "@/components/ui/progress";
import { Badge } from "@/components/ui/badge";
import { useAuthStore } from "@/stores/auth";

type StageStatus = "pending" | "running" | "completed" | "error";

export interface AnalysisNode {
  id: string;
  name: string;
  description: string;
  status: StageStatus;
}

interface ProgressStage {
  id: string;
  name: string;
  range: [number, number];
}

const NODES: AnalysisNode[] = [
  {
    id: "document_ingestion",
    name: "N1",
    description: "Carga de los documentos",
    status: "pending",
  },
  {
    id: "pii_anonymizer",
    name: "N2",
    description: "Anonimización de datos personales",
    status: "pending",
  },
  {
    id: "router",
    name: "N3",
    description: "Selección del tipo de análisis",
    status: "pending",
  },
  {
    id: "risk_extractor",
    name: "N4",
    description: "Extracción de riesgos",
    status: "pending",
  },
  {
    id: "wbs_extractor",
    name: "N5",
    description: "Extracción del desglose (WBS)",
    status: "pending",
  },
  {
    id: "stakeholder_extractor",
    name: "N6",
    description: "Identificación de partes interesadas",
    status: "pending",
  },
  {
    id: "raci_generator",
    name: "N7",
    description: "Generación de la matriz RACI",
    status: "pending",
  },
  {
    id: "coherence_scorer",
    name: "N8",
    description: "Cálculo del índice de coherencia",
    status: "pending",
  },
  {
    id: "budget_parser",
    name: "N9",
    description: "Lectura del presupuesto",
    status: "pending",
  },
  {
    id: "knowledge_graph_builder",
    name: "N10",
    description: "Mapa de relaciones entre documentos",
    status: "pending",
  },
  {
    id: "decision_intelligence",
    name: "N11",
    description: "Análisis de decisiones",
    status: "pending",
  },
  {
    id: "critique",
    name: "N12",
    description: "Control de calidad",
    status: "pending",
  },
  {
    id: "human_interrupt",
    name: "N13",
    description: "Revisión humana",
    status: "pending",
  },
  {
    id: "citation_validator",
    name: "N15",
    description: "Validación de citas",
    status: "pending",
  },
  {
    id: "final_assembler",
    name: "N16",
    description: "Ensamblado final",
    status: "pending",
  },
  {
    id: "save_to_db",
    name: "N17",
    description: "Guardado",
    status: "pending",
  },
];

const USER_FACING_STAGES: ProgressStage[] = [
  {
    id: "reading",
    name: "Lectura de documentos",
    range: [1, 3],
  },
  {
    id: "extracting",
    name: "Extracción y contraste",
    range: [4, 11],
  },
  {
    id: "quality",
    name: "Revisión de calidad",
    range: [12, 15],
  },
  {
    id: "finalizing",
    name: "Finalización",
    range: [16, 17],
  },
];

function stageForStep(step: unknown) {
  const stageNumber = typeof step === "number" ? step : Number(step ?? 1);
  const safeStage = Number.isFinite(stageNumber) ? stageNumber : 1;

  return (
    USER_FACING_STAGES.find(
      (stage) => safeStage >= stage.range[0] && safeStage <= stage.range[1],
    ) ?? USER_FACING_STAGES[0]
  );
}

function statusForStage(stage: ProgressStage, currentStage: ProgressStage | null): StageStatus {
  if (!currentStage) {
    return "pending";
  }

  if (stage.id === currentStage.id) {
    return "running";
  }

  return stage.range[1] < currentStage.range[0] ? "completed" : "pending";
}

function statusBadgeLabel(hasError: boolean, isComplete: boolean): string {
  if (hasError) return "Error";
  if (isComplete) return "Completado";
  return "En curso";
}

function progressHeadline(
  error: string | null,
  isComplete: boolean,
  currentStage: ProgressStage | null,
): string {
  if (error) return error;
  if (isComplete) return "Completado";
  if (currentStage) return `En curso: ${currentStage.name}`;
  return "Iniciando...";
}

interface AnalysisProgressTrackerProps {
  projectId: string;
  onComplete?: (result: unknown) => void;
  onError?: (error: string) => void;
}

export function AnalysisProgressTracker({
  projectId,
  onComplete,
  onError,
}: AnalysisProgressTrackerProps) {
  const [nodes, setNodes] = useState<AnalysisNode[]>(NODES);
  const [currentStage, setCurrentStage] = useState<ProgressStage | null>(null);
  const [overallProgress, setOverallProgress] = useState(0);
  const [isComplete, setIsComplete] = useState(false);
  const [error, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    if (!projectId) return;

    // Re-initialise per (re)connect so a new analysis never inherits a prior run's state.
    setNodes(NODES);
    setCurrentStage(null);
    setOverallProgress(0);
    setIsComplete(false);
    setLocalError(null);

    const { token } = useAuthStore.getState();
    if (!token) {
      const message = "La sesión ha caducado";
      setLocalError(message);
      handleAuthErrorStatus(401);
      if (onError) onError(message);
      return;
    }

    const eventSource = new EventSource(
      getStreamProjectProcessingUrl(projectId),
      { withCredentials: true },
    );

    eventSource.addEventListener("stage", (event) => {
      try {
        const data = JSON.parse(event.data);
        const stage = stageForStep(data.stage);
        const node = NODES[Math.max(0, (data.stage ?? 1) - 1)];
        if (node) {
          updateNodeStatus(node.id, "completed");
        }
        setCurrentStage(stage);
        setOverallProgress(data.progress ?? 0);
      } catch (e) {
        console.error("Error parsing SSE data", e);
      }
    });

    eventSource.addEventListener("complete", (event) => {
      // The terminal state must NEVER depend on the payload parsing. `JSON.parse` used to be
      // the first statement inside this try, so a malformed/empty `complete` payload threw
      // before ANY setter ran: isComplete stayed false and the UI was left asserting
      // "Currently: Finalizing" at 100% with a live spinner, even though the analysis had
      // finished. A `stage` event for step 16-17 already puts the UI at Finalizing/100 while
      // still RUNNING (which is correct during final assembly), so `complete` is the only
      // signal that flips the run to COMPLETED — it has to be unconditional.
      let data: unknown = null;
      try {
        data = JSON.parse(event.data);
      } catch (e) {
        console.error("Error parsing completion data", e);
      }

      setOverallProgress(100);
      setCurrentStage(USER_FACING_STAGES[USER_FACING_STAGES.length - 1]);
      setIsComplete(true);
      setNodes((prev) => prev.map((node) => ({ ...node, status: "completed" })));
      if (onComplete) onComplete(data);
      eventSource.close();
    });

    eventSource.onerror = () => {
      const hasToken = !!useAuthStore.getState().token;
      const message = hasToken
        ? "Se interrumpió el seguimiento del procesamiento"
        : "La sesión ha caducado";
      setLocalError(message);
      if (!hasToken) {
        handleAuthErrorStatus(401);
      }
      if (onError) onError(message);
    };

    return () => eventSource.close();
  }, [projectId]);

  const updateNodeStatus = (nodeId: string, status: StageStatus) => {
    setNodes((prev) =>
      prev.map((node) => (node.id === nodeId ? { ...node, status } : node)),
    );
  };

  return (
    <div className="space-y-6 rounded-xl border bg-card p-6 shadow-sm">
      <div className="flex items-center justify-between">
        <div className="space-y-1">
          <h3 className="text-lg font-semibold">Progreso del análisis</h3>
          <p className="text-sm text-muted-foreground">
            Sigue la lectura de documentos, la extracción, la revisión de calidad y la finalización.
          </p>
        </div>
        <Badge
          variant={error ? "destructive" : "outline"}
          className="px-3 py-1"
        >
          {statusBadgeLabel(Boolean(error), isComplete)}
        </Badge>
      </div>

      <div className="space-y-2">
        <div className="flex justify-between text-sm font-medium">
          <span>
            {progressHeadline(error, isComplete, currentStage)}
          </span>
          <span>{Math.round(overallProgress)}%</span>
        </div>
        <Progress value={overallProgress} className="h-2" />
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {USER_FACING_STAGES.map((stage) => {
          const status = isComplete ? "completed" : statusForStage(stage, currentStage);

          return (
            <div
              key={stage.id}
              className={`flex items-center gap-3 rounded-lg border p-3 transition-colors ${
                status === "completed"
                  ? "border-primary/20 bg-primary/5"
                  : status === "running"
                    ? "border-primary bg-primary/5"
                    : "border-muted bg-muted/30"
              }`}
            >
              {status === "completed" ? (
                <CheckCircle2 className="h-4 w-4 text-primary" />
              ) : status === "running" ? (
                <Loader2 className="h-4 w-4 animate-spin text-primary" />
              ) : (
                <Circle className="h-4 w-4 text-muted-foreground" />
              )}
              <span className="text-sm font-medium">{stage.name}</span>
            </div>
          );
        })}
      </div>

      <details className="rounded-lg border bg-muted/20 p-3 text-sm">
        <summary className="cursor-pointer font-medium text-muted-foreground">
          Detalle técnico
        </summary>
        <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4 md:grid-cols-6 lg:grid-cols-9">
          {nodes.map((node) => (
          <div
            key={node.id}
            className={`flex flex-col items-center gap-1 rounded-lg border p-2 text-center transition-colors ${
              node.status === "completed"
                ? "border-primary/20 bg-primary/5"
                : node.status === "running"
                  ? "border-primary animate-pulse"
                  : node.status === "error"
                    ? "border-destructive/20 bg-destructive/5"
                    : "border-muted bg-muted/30"
            }`}
            title={node.description}
          >
            <div className="mb-1">
              {node.status === "completed" && (
                <CheckCircle2 className="h-4 w-4 text-primary" />
              )}
              {node.status === "running" && (
                <Loader2 className="h-4 w-4 animate-spin text-primary" />
              )}
              {node.status === "pending" && (
                <Circle className="h-4 w-4 text-muted-foreground" />
              )}
              {node.status === "error" && (
                <AlertCircle className="h-4 w-4 text-destructive" />
              )}
            </div>
            <span
              className={`text-[10px] font-bold uppercase tracking-wider ${
                node.status === "completed" || node.status === "running"
                  ? "text-primary"
                  : "text-muted-foreground"
              }`}
            >
              {node.name}
            </span>
          </div>
          ))}
        </div>
      </details>
    </div>
  );
}
