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
        clause_reference: { number: "3.2", page: 1, page_end: 1 },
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
        clause_reference: { number: privateId, page: 3, page_end: 3 },
        activity_code: privateId,
      })),
    },
  },
};

const cappedDeliverables = {
  ...mixed.deliverables,
  score: 59,
  band: "at_risk",
  confidence: "verified",
  reason_code: "deliverables_scored",
  reason_text: "Un entregable crítico se aceptó tarde.",
  inputs: { ...mixed.deliverables.inputs, uncapped_score: 75 },
  caps_applied: [
    { code: "late_critical_deliverable", limit: 59, evidence_ids: ["E-01"] },
  ],
};

function capsExample(mode: string) {
  return {
    ...mixed,
    deliverables:
      mode === "supera-59"
        ? { ...cappedDeliverables, score: 60, band: "watch" }
        : cappedDeliverables,
    contract_v1:
      mode === "supera-39"
        ? { ...mixed.contract_v1, score: 40, band: "at_risk" }
        : mixed.contract_v1,
  };
}

export function healthHandler(options: URLSearchParams) {
  return http.get(`/api/v1/projects/${projectId}/health`, () => {
    if (options.has("sin-b10")) return HttpResponse.json(legacy);
    if (options.has("referencias-ausentes"))
      return HttpResponse.json({
        ...legacy,
        b10: {
          ...mixed,
          schedule: {
            ...mixed.schedule,
            inputs: {
              ...mixed.schedule.inputs,
              milestones: mixed.schedule.inputs.milestones.map((row) => ({
                ...row,
                milestone_title: null,
                milestone_title_missing_reason: "milestone_title_missing",
                clause_reference: null,
                clause_reference_missing_reason: "clause_reference_missing",
                activity_code: null,
                activity_code_missing_reason: "approved_activity_missing",
              })),
            },
          },
        },
      });
    const capMode = options.get("topes");
    if (capMode)
      return HttpResponse.json({ ...legacy, b10: capsExample(capMode) });
    if (options.get("ids-internos") === "2")
      return HttpResponse.json({
        ...legacy,
        b10: {
          ...uuidInjection,
          cost: {
            ...uuidInjection.cost,
            inputs: {
              ...uuidInjection.cost.inputs,
              lines: uuidInjection.cost.inputs.lines.map((line) => ({
                ...line,
                item_code: privateId,
              })),
            },
          },
        },
      });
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
