/** Test Suite ID: TS-WEB-JV1-T4-HEALTH. Local preview only; not an API definition. */
import type { B10DimensionCards } from "@/components/features/health/HealthB10Dimensions";
import type { HealthVector } from "@/lib/api/generated/models";
import { http, HttpResponse } from "@/mocks/msw";
import { b10 as mixed } from "./t3-mixed-example.json";
import scheduleMissing from "./schedule-missing.json";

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

export function healthHandler(missingSchedule: boolean) {
  return http.get(`/api/v1/projects/${projectId}/health`, () =>
    HttpResponse.json({
      ...legacy,
      b10: missingSchedule ? { ...mixed, schedule: scheduleMissing } : mixed,
    }),
  );
}

type FixtureB10 = Omit<typeof mixed, "schedule"> & {
  schedule: typeof mixed.schedule | typeof scheduleMissing;
};
type FixtureResult = FixtureB10[keyof Omit<FixtureB10, "cutoff">];
type DisplayCard = B10DimensionCards[keyof B10DimensionCards];
type DisplayDetails = Pick<DisplayCard, "inputs" | "caps">;
const percent = new Intl.NumberFormat("es-ES", {
  style: "percent",
  maximumFractionDigits: 2,
});
const date = new Intl.DateTimeFormat("es-ES", {
  dateStyle: "short",
  timeZone: "UTC",
});

function mapPreviewCard(
  result: FixtureResult,
  details: DisplayDetails,
): DisplayCard {
  const { score, band, reason_text: reason, reason_code, confidence } = result;
  const audit = {
    ...details,
    confidence: confidence === "verified" ? "verificada" : "insuficiente",
  };
  if (
    score !== null &&
    (band === "healthy" ||
      band === "watch" ||
      band === "at_risk" ||
      band === "critical")
  ) {
    return { score, band, reason, ...audit };
  }
  if (score !== null || band !== "no_data")
    throw new Error("Inconsistent fixture score and band");
  if (reason_code === "schedule_missing") {
    return {
      score,
      band,
      reason,
      action: {
        label: "Ir a Documentos",
        href: `/projects/${projectId}/documents`,
      },
      ...audit,
    };
  }
  if (reason_code === "deliverables_missing") {
    return {
      score,
      band,
      reason,
      actionUnavailable:
        "Aún no hay un lugar en C2Pro para incorporar el registro de aceptación.",
      ...audit,
    };
  }
  throw new Error("Unknown null reason in Health fixture");
}

function money({
  amount,
  currency,
}: FixtureB10["cost"]["inputs"]["contracted"]) {
  return new Intl.NumberFormat("es-ES", { style: "currency", currency }).format(
    Number(amount),
  );
}

export function fixtureCards(
  vector: HealthVector | undefined,
): B10DimensionCards | undefined {
  // No guessed extension to the generated types leaks into app code. The actual
  // mixed response and local negative variant are the only MSW inputs in this page.
  const b10 = (vector as (HealthVector & { b10: FixtureB10 }) | undefined)?.b10;
  if (!b10) return undefined;
  const { schedule, cost, deliverables, contract_v1: contract } = b10;
  const scheduleFacts: DisplayDetails["inputs"] =
    schedule.inputs.largest_delay_days === null
      ? []
      : [
          {
            label: "Mayor retraso",
            value: `${schedule.inputs.largest_delay_days} días`,
          },
          {
            label: "Retraso que llevaría la puntuación a cero",
            value: `${schedule.inputs.delay_threshold_days} días`,
          },
          ...(schedule.inputs.approved_baseline
            ? [
                {
                  label: "Referencia aprobada",
                  value: schedule.inputs.approved_baseline.locator,
                },
              ]
            : []),
          ...schedule.inputs.milestones.flatMap((milestone, index) => {
            const prefix =
              milestone.id === schedule.inputs.completion_milestone_id
                ? "Fin del contrato"
                : `Hito ${index + 1}`;
            return [
              {
                label: `${prefix}: fecha contractual`,
                value: `${date.format(new Date(milestone.due.date))} · ${milestone.due.source.locator}`,
              },
              {
                label: `${prefix}: fecha prevista`,
                value: `${date.format(new Date(milestone.forecast.date))} · ${milestone.forecast.source.locator}`,
              },
            ];
          }),
        ];
  return {
    schedule: mapPreviewCard(schedule, { inputs: scheduleFacts, caps: [] }),
    cost: mapPreviewCard(cost, {
      inputs: [
        {
          label: "Presupuesto contratado",
          value: money(cost.inputs.contracted),
        },
        {
          label: "Origen del importe contratado",
          value: cost.inputs.contracted.source.locator,
        },
        { label: "Previsión al cierre", value: money(cost.inputs.forecast) },
        {
          label: "Origen de la previsión",
          value: cost.inputs.forecast.source.locator,
        },
        {
          label: "Sobrecoste previsto",
          value: percent.format(Number(cost.inputs.deviation_ratio)),
        },
        {
          label: "Sobrecoste que llevaría la puntuación a cero",
          value: percent.format(Number(cost.inputs.overrun_threshold)),
        },
      ],
      caps: [],
    }),
    deliverables: mapPreviewCard(deliverables, { inputs: [], caps: [] }),
    contract: mapPreviewCard(contract, {
      inputs: [
        {
          label: "Documento revisado",
          value: contract.inputs.approved_contract.locator,
        },
        {
          label: "Peso de las condiciones cumplidas",
          value: `${contract.inputs.compliant_weight} de ${contract.inputs.total_weight}`,
        },
        {
          label: "Puntuación antes del tope",
          value: String(contract.inputs.uncapped_score),
        },
        {
          label: "Dónde se comprobó el incumplimiento",
          value: contract.inputs.controls
            .filter(({ id }) =>
              contract.inputs.critical_failure_ids.includes(id),
            )
            .flatMap(({ evidence }) => evidence.map(({ locator }) => locator))
            .join(", "),
        },
      ],
      caps: contract.caps_applied.map(({ code, limit }) => {
        if (code !== "critical_contract_failure")
          throw new Error("Unknown contract cap in Health fixture");
        return {
          label: "Tope por una condición crítica incumplida",
          value: `${limit} puntos`,
        };
      }),
    }),
  };
}
