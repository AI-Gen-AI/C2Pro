"use client";

/**
 * Test Suite ID: TS-E2E-COH-V1-09
 * Demo route for Coherence v1 customer-facing QA scenarios.
 *
 * La portada enlaza aquí desde «Ver demo ilustrativa», así que lo que se ve por
 * defecto es una demostración presentable en español: los mandos de QA (cambiar
 * de escenario y la previsualización del correo) solo aparecen con ?qa=1.
 */

import { useEffect, useState } from "react";
import { AlertReviewCenter } from "@/components/features/alerts/AlertReviewCenter";
import { CoherenceClient } from "@/components/coherence/CoherenceClient";
import type { DashboardSummary } from "@/lib/api/contracts";

const CONTRACT_ONLY_SUMMARY: DashboardSummary = {
  project_id: "proj_demo_001",
  tenant_id: "tenant-demo",
  coherence_score: null,
  global_score: null,
  sub_scores: {},
  weights_used: {},
  alert_count: 1,
  document_count: 1,
  methodology_version: "v1",
  score_version: "coherence-v1",
  score_reason: "insufficient_evidence",
  score_missing_dimensions: ["schedule", "budget"],
  last_updated: "2026-05-01T00:00:00Z",
};

const FULL_TRIPLET_SUMMARY: DashboardSummary = {
  project_id: "proj_demo_001",
  tenant_id: "tenant-demo",
  coherence_score: 82,
  global_score: 82,
  sub_scores: {
    SCOPE: 84,
    BUDGET: 78,
    QUALITY: 86,
    TECHNICAL: 80,
    LEGAL: 88,
    TIME: 76,
  },
  weights_used: {
    SCOPE: 0.17,
    BUDGET: 0.17,
    QUALITY: 0.16,
    TECHNICAL: 0.16,
    LEGAL: 0.17,
    TIME: 0.17,
  },
  alert_count: 3,
  document_count: 3,
  methodology_version: "v1",
  score_version: "coherence-v1",
  score_reason: null,
  score_missing_dimensions: [],
  last_updated: "2026-05-01T00:00:00Z",
};

const HISTORICAL_V0_SUMMARY: DashboardSummary = {
  ...FULL_TRIPLET_SUMMARY,
  coherence_score: 91,
  global_score: 91,
  score_version: "coherence-v1",
  methodology_version: "v0",
  last_updated: "2026-04-15T00:00:00Z",
};

export default function DemoCoherenceV1Page() {
  const [summary, setSummary] = useState<DashboardSummary>(CONTRACT_ONLY_SUMMARY);
  const [showQa, setShowQa] = useState(false);

  // window.location en un efecto, no useSearchParams: la página es cliente y así
  // no hace falta envolverla en Suspense para el prerenderizado.
  useEffect(() => {
    setShowQa(new URLSearchParams(window.location.search).get("qa") === "1");
  }, []);

  return (
    <main className="mx-auto max-w-6xl space-y-6 px-4 py-8">
      <div className="flex flex-col gap-3 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-xs font-semibold uppercase tracking-normal text-muted-foreground">
            Demostración · Coherencia
          </p>
          <h1 className="text-2xl font-semibold">Coherencia del proyecto</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Datos de ejemplo: ni los documentos ni las cifras pertenecen a un
            cliente real.
          </p>
        </div>
        {showQa ? (
          <>
            <button
              className="inline-flex h-10 items-center justify-center rounded-md bg-primary px-4 text-sm font-semibold text-primary-foreground"
              type="button"
              onClick={() => setSummary(FULL_TRIPLET_SUMMARY)}
            >
              Añadir cronograma y presupuesto
            </button>
            <button
              className="inline-flex h-10 items-center justify-center rounded-md border border-border bg-background px-4 text-sm font-semibold"
              type="button"
              onClick={() => setSummary(HISTORICAL_V0_SUMMARY)}
            >
              Ver fila histórica v0
            </button>
          </>
        ) : null}
      </div>

      <CoherenceClient summary={summary} />

      {showQa ? (
        <section
          aria-label="Previsualización del correo"
          className="rounded-md border bg-card p-5 text-sm shadow-sm"
        >
          <p className="text-xs font-semibold uppercase tracking-normal text-muted-foreground">
            Previsualización del correo
          </p>
          <h2 className="mt-1 text-lg font-semibold">El índice de coherencia v1 está activo</h2>
          <p className="mt-2 text-muted-foreground">
            Las puntuaciones nuevas ponderan la gravedad de cada hallazgo, su
            confianza y el alcance del proyecto. Un proyecto con solo el contrato
            queda como auditoría incompleta hasta que lleguen el cronograma y el
            presupuesto.
          </p>
        </section>
      ) : null}

      <AlertReviewCenter
        projectId="proj_demo_001"
        alerts={[
          {
            id: "auditoria-incompleta",
            title: "Falta la evidencia de cronograma y presupuesto",
            severity: "medium",
            status: summary.coherence_score == null ? "pending" : "approved",
            clauseId: "Sin cláusula",
            assignee: "Jefatura de proyecto",
          },
          {
            id: "indemnizacion-302",
            title: "La indemnización por propiedad intelectual no tiene tope y choca con el límite del licenciante",
            severity: "high",
            status: "pending",
            clauseId: "Cláusula 302",
            assignee: "Asesoría jurídica",
          },
        ]}
      />
    </main>
  );
}
