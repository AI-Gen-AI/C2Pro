/** Test Suite ID: TS-WEB-JV1-T4-HEALTH. Local preview only; not an API definition. */
import type { HealthVector } from "@/lib/api/generated/models";
import { http, HttpResponse } from "@/mocks/msw";
import { b10 as mixed } from "./t3-mixed-example.json";
import scheduleMissing from "./schedule-missing.json";
import costPartial from "./cost-partial.json";

export const projectId = "proyecto-sintetico";
const documentId = "contrato-sintetico";
const revisionId = "revision-sintetica-3";

const legacy = {
  project_id: projectId,
  tenant_id: "organizacion-sintetica",
  computed_at: mixed.cutoff,
  composite_score: 76,
  composite_band: "watch",
  dimensions: [
    {
      dimension: "risk",
      score: 81,
      band: "healthy",
      confidence: 0.9,
      evidence: [{ ref_id: "R-01", source: "contrato", tier: "verified" }],
    },
  ],
  single_document_evidence_granularity: "clause",
  single_document_coverage: {
    document_id: documentId,
    assessments: [
      {
        category: "BUDGET",
        state: "present",
        evidence_count: 1,
        evidence_clause_ids: ["CL-03"],
      },
    ],
  },
  risk_coverage: {
    status: "partial",
    extracted: 3,
    included: 2,
    excluded: 1,
    excluded_risks: [
      {
        title: "Renovación de la garantía de obra",
        reason: "unverified_quote",
        document_id: documentId,
        revision_id: revisionId,
      },
    ],
  },
} satisfies HealthVector;

export const schedulePartial = {
  ...mixed.schedule,
  inputs: {
    ...mixed.schedule.inputs,
    coverage: "partial",
    milestones: [
      ...mixed.schedule.inputs.milestones,
      {
        id: "relative-milestone",
        due: null,
        actual: null,
        forecast: null,
        linked: true,
        comparison_basis: null,
        delay_days: null,
        relative_contract_source: {
          ...mixed.schedule.inputs.milestones[0].due!.source,
          locator: "p. 1, cláusula 3.2",
        },
        exclusion_reason: "Plazo sin fecha fija: depende de un hito",
      },
    ],
  },
};

export function healthHandler(options: URLSearchParams) {
  return http.get(`/api/v1/projects/${projectId}/health`, () => {
    if (options.has("sin-b10")) return HttpResponse.json(legacy);
    return HttpResponse.json({
      ...legacy,
      b10: options.has("b10-no-valido")
        ? { ...mixed, cost: null }
        : {
            ...mixed,
            schedule: options.has("sin-cronograma")
              ? scheduleMissing
              : options.has("plazo-parcial")
                ? schedulePartial
                : mixed.schedule,
            cost: options.has("coste-sin-total")
              ? {
                  ...costPartial,
                  reason_code: "budget_forecast_missing",
                  reason_text:
                    "No comparable: falta el total de la previsión. Corrige el Excel y sube una revisión completa.",
                }
              : options.has("coste-parcial")
                ? costPartial
                : mixed.cost,
          },
    });
  });
}
