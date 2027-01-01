"use client";

import { Button } from "@/components/ui/button";
import { deriveTripletChecklist } from "@/components/features/documents/TripletChecklist";
import {
  CONTRACT_ANALYZED_MESSAGE,
  CONTRACT_PENDING_MESSAGE,
  useProjectCoherenceActions,
} from "@/hooks/useProjectCoherenceActions";
import { useProjectDocuments } from "@/hooks/useProjectDocuments";
import { useSelectiveRun } from "@/lib/pilot-review/use-selective-run";

type CoherenceActionsProps = {
  projectId: string;
};

export function CoherenceActions({ projectId }: CoherenceActionsProps) {
  const { documents } = useProjectDocuments(projectId);
  const { selective } = useSelectiveRun(projectId);
  const checklist = deriveTripletChecklist(documents, { selective });
  const { evaluateCoherence, isEvaluating, contractPendingApproval } =
    useProjectCoherenceActions(projectId, { selective });
  const disabled = !checklist.complete || isEvaluating;

  return (
    <section className="rounded-lg border bg-card p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="space-y-1">
          <h2 className="text-sm font-semibold">Evaluación de coherencia</h2>
          <p className="text-sm text-muted-foreground">
            Puedes revisar el contrato por separado. Añade el presupuesto y el cronograma para evaluar la coherencia.
          </p>
        </div>
        <Button
          type="button"
          className="rounded-xl"
          disabled={disabled}
          title={
            checklist.complete
              ? undefined
              : "Puedes revisar el contrato por separado. Añade el presupuesto y el cronograma para evaluar la coherencia."
          }
          onClick={() => void evaluateCoherence()}
        >
          {isEvaluating ? "Evaluando..." : "Evaluar coherencia"}
        </Button>
      </div>
      {contractPendingApproval ? (
        <p
          role="status"
          data-testid="contract-pending-approval"
          className="mt-4 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900"
        >
          {selective ? CONTRACT_ANALYZED_MESSAGE : CONTRACT_PENDING_MESSAGE}
        </p>
      ) : null}
    </section>
  );
}
