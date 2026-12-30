"use client";

/** Alertas of a B1 run: the full risk register with the "Controles EPC" facet. */
import { useState } from "react";
import { controlStatusTable } from "@/lib/pilot-review/findings";
import type { PilotReport } from "@/lib/pilot-review/use-pilot-findings";
import { useFindingDecision } from "@/lib/pilot-review/use-finding-decision";
import { AiNotice } from "./AiNotice";
import { ControlsFacet } from "./ControlsFacet";
import { RiskRegister } from "./RiskRegister";

export function AlertsRegister({ projectId, report }: Readonly<{ projectId: string; report: PilotReport }>) {
  const [control, setControl] = useState<string | null>(null);
  const decide = useFindingDecision(projectId);
  const controls = controlStatusTable(report.findings, report.coverage);
  return (
    <div className="space-y-4" data-testid="alerts-register">
      <h1 className="text-xl font-bold tracking-tight">Hallazgos del contrato</h1>
      <AiNotice />
      <div className="grid gap-4 lg:grid-cols-[20rem_minmax(0,1fr)]">
        <ControlsFacet controls={controls} selected={control} onSelect={setControl} />
        <RiskRegister projectId={projectId} findings={report.findings} documentId={report.documentId}
          controlFilter={control} onControlFilterChange={setControl} onDecide={decide} testId="alerts-risk-register" />
      </div>
    </div>
  );
}
