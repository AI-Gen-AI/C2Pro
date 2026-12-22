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
        milestone_title: "Hito de estructura",
        clause_code: "3.2",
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

const privateId = "a1b2c3d4-5678-4abc-8000-a1234567890d";
const uuidInjection = {
  ...mixed,
  cost: {
    ...mixed.cost,
    reason_text: `Motivo interno ${privateId}`,
    inputs: {
      ...mixed.cost.inputs,
      lines: mixed.cost.inputs.lines.map((row) => ({
        ...row,
        id: privateId,
        contracted: row.contracted && {
          ...row.contracted,
          source: { ...row.contracted.source, locator: `Origen ${privateId}` },
        },
      })),
    },
  },
  schedule: {
    ...mixed.schedule,
    inputs: {
      ...mixed.schedule.inputs,
      milestones: mixed.schedule.inputs.milestones.map((row) => ({
        ...row,
        milestone_title: `Nombre ${privateId}`,
        clause_code: privateId,
        activity_code: privateId,
      })),
    },
  },
};

export function healthHandler(options: URLSearchParams) {
  return http.get(`/api/v1/projects/${projectId}/health`, () => {
    if (options.has("sin-b10")) return HttpResponse.json(legacy);
    return HttpResponse.json({
      ...legacy,
      b10: options.has("b10-no-valido")
        ? { ...mixed, cost: null }
        : options.has("ids-internos")
          ? uuidInjection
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
