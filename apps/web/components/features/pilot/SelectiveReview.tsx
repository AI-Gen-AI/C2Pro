"use client";

/** Revisión of a B1 run: the risk register with tabs "Requieren tu decisión (N)" (default) and "Todos (M)". */
import { useState } from "react";
import { needsDecision } from "@/lib/pilot-review/findings";
import { isDecided } from "@/lib/pilot-review/risk-register";
import { useFindingDecision } from "@/lib/pilot-review/use-finding-decision";
import type { PilotReport } from "@/lib/pilot-review/use-pilot-findings";
import { AiNotice } from "./AiNotice";
import { RiskRegister } from "./RiskRegister";

type Tab = "decision" | "all";

export function SelectiveReview({ projectId, report }: Readonly<{ projectId: string; report: PilotReport }>) {
  const [tab, setTab] = useState<Tab>("decision");
  const decide = useFindingDecision(projectId);
  // A decided finding leaves the "decision" tab; it stays in "Todos" with its new state.
  const gated = report.findings.filter((finding) => needsDecision(finding) && !isDecided(finding));
  const tabs: Array<{ id: Tab; label: string }> = [
    { id: "decision", label: `Requieren tu decisión (${gated.length})` },
    { id: "all", label: `Todos (${report.findings.length})` },
  ];
  return (
    <section className="space-y-3" data-testid="selective-review">
      <h1 className="text-xl font-bold tracking-tight">Revisión de hallazgos</h1>
      <AiNotice />
      <p className="text-sm text-muted-foreground" data-testid="selective-review-help">
        Solo los críticos, las discrepancias y las citas sin verificar necesitan tu decisión. El resto lo acepta C2Pro automáticamente y lo verás como «Aceptado por C2Pro» en Todos; puedes confirmarlo o marcarlo «No procede».
      </p>
      <div role="tablist" aria-label="Hallazgos a revisar" className="flex gap-2 border-b">
        {tabs.map((item) => (
          <button key={item.id} type="button" role="tab" id={`review-tab-${item.id}`} aria-selected={tab === item.id}
            aria-controls="review-tabpanel"
            className={`border-b-2 px-3 py-2 text-sm font-medium ${tab === item.id ? "border-primary text-foreground" : "border-transparent text-muted-foreground"}`}
            onClick={() => setTab(item.id)} data-testid={`review-tab-${item.id}`}>
            {item.label}
          </button>
        ))}
      </div>
      <div role="tabpanel" id="review-tabpanel" aria-labelledby={`review-tab-${tab}`}>
        <RiskRegister projectId={projectId} findings={tab === "decision" ? gated : report.findings}
          documentId={report.documentId} gatedFirst onDecide={decide}
          emptyMessage="No queda ningún hallazgo por decidir." testId="review-risk-register" />
      </div>
    </section>
  );
}
