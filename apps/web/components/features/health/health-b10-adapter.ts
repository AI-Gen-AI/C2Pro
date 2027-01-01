/** Test Suite ID: TS-WEB-JV1-T4-HEALTH. Read adapter for T3 checkpoint 2a164bb9. */
import { z } from "zod";

import type { B10DimensionCards } from "./HealthB10Dimensions";
import { buyerText } from "./health-b10-buyer-text";

type DisplayCard = B10DimensionCards[keyof B10DimensionCards];
type AuditRow = DisplayCard["inputs"][number];
type ScoredBand = Extract<DisplayCard, { score: number }>["band"];

// Only read fields used by the panel. Keep the boundary runtime-checked until
// T3 lands and the production client can be generated from the merged API.
const text = z.string().trim().min(1);
const count = z.number().int().nonnegative();
const score = z.number().min(0).max(100);
const dateOnly = z.iso.date();
const decimal = z.custom<`${number}`>(
  (value) =>
    typeof value === "string" && /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(value),
);
const evidence = z.object({
  revision_id: z.uuid(),
  locator: text,
  observed_at: z.iso.datetime({ offset: true }),
});
const dated = z.object({ date: dateOnly, source: evidence });
const amount = z.object({
  amount: decimal,
  currency: z.string().regex(/^[A-Z]{3}$/),
  source: evidence,
});
const basis = z.enum(["actual", "forecast"]);
const caps = z.array(
  z.object({
    code: z.enum(["late_critical_deliverable", "critical_contract_failure"]),
    limit: count.max(100),
    evidence_ids: z.array(text),
  }),
);
const history = z.object({
  original: evidence,
  contractual_change: evidence.nullish(),
  internal_replan: evidence.nullish(),
});

const reasonCode = z.enum([
  "snapshot_not_assessed",
  "schedule_missing",
  "schedule_baseline_missing",
  "milestone_evidence_incomplete",
  "forecast_cadence_unknown",
  "forecast_expired",
  "budget_contracted_missing",
  "budget_forecast_missing",
  "budget_total_incomplete",
  "budget_scope_mismatch",
  "budget_tax_basis_mismatch",
  "budget_currency_mismatch",
  "contracted_total_not_positive",
  "deliverables_missing",
  "deliverables_evidence_incomplete",
  "deliverables_none_due",
  "contract_missing",
  "contract_controls_incomplete",
  "contract_controls_none_apply",
  "schedule_scored",
  "cost_scored",
  "deliverables_scored",
  "contract_scored",
]);
const common = z.object({
  score: score.nullable(),
  band: z.enum(["healthy", "watch", "at_risk", "critical", "no_data"]),
  confidence: z.enum(["verified", "insufficient"]),
  reason_code: reasonCode,
  reason_text: text,
  caps_applied: caps,
  formula_version: text,
});
const missingReferenceLabel = {
  contract_reference_unverified:
    "La referencia contractual no está verificada.",
  milestone_title_missing:
    "La fuente contractual no indica el nombre del hito.",
  clause_reference_missing: "No constan el número y la página de la cláusula.",
  approved_activity_missing:
    "No hay código de actividad en el cronograma aprobado.",
  activity_not_applicable: "No aplica a un plazo sin fecha fija.",
  commercial_item_code_missing:
    "La partida no tiene un código comercial disponible.",
} as const;
const missingReference = z.enum(
  Object.keys(missingReferenceLabel) as [
    keyof typeof missingReferenceLabel,
    ...(keyof typeof missingReferenceLabel)[],
  ],
);
const relativeReason = "Plazo sin fecha fija: depende de un hito";
const schedule = common.extend({
  inputs: z.object({
    approved_baseline: evidence.nullish(),
    coverage: z.enum(["complete", "partial", "insufficient"]).optional(),
    history: history.nullish(),
    milestones: z
      .array(
        z.object({
          id: text,
          milestone_title: text.nullish(),
          milestone_title_missing_reason: missingReference.nullish(),
          clause_reference: z
            .object({
              number: text,
              page: count.min(1),
              page_end: count.min(1),
            })
            .refine(({ page, page_end }) => page_end >= page)
            .nullish(),
          clause_reference_missing_reason: missingReference.nullish(),
          activity_code: text.nullish(),
          activity_code_missing_reason: missingReference.nullish(),
          due: dated.nullish(),
          forecast: dated.nullish(),
          actual: dated.nullish(),
          comparison_basis: basis.nullish(),
          delay_days: count.nullish(),
          exclusion_reason: z.literal(relativeReason).nullish(),
          relative_contract_source: evidence.nullish(),
        }),
      )
      .default([]),
    completion_milestone_id: text.nullish(),
    delay_threshold_days: count,
    largest_delay_days: count.nullish(),
  }),
});
const cost = common.extend({
  inputs: z.object({
    contracted: amount.nullish(),
    forecast: amount.nullish(),
    contracted_source: evidence.nullish(),
    forecast_source: evidence.nullish(),
    history: history.nullish(),
    partial: z.boolean(),
    totals_complete: z.boolean(),
    scope_reconciled: z.boolean(),
    tax_basis_matches: z.boolean(),
    mixed_currencies: z.boolean(),
    overrun_threshold: decimal,
    deviation_ratio: decimal.nullish(),
    deviation_amount: decimal.nullish(),
    currency: z
      .string()
      .regex(/^[A-Z]{3}$/)
      .nullish(),
    lines: z
      .array(
        z.object({
          id: text,
          item_code: text.nullish(),
          item_code_missing_reason: missingReference.nullish(),
          contracted: amount.nullish(),
          forecast: amount.nullish(),
          deviation_amount: decimal.nullish(),
        }),
      )
      .default([]),
    exclusions: z.array(
      z.object({
        side: z.enum(["contracted", "forecast"]),
        scope: z.enum(["sheet", "row"]),
        sheet: text,
        locator: text,
        item_code: text.nullish(),
        reason_text: text,
      }),
    ),
  }),
});
const deliverables = common.extend({
  inputs: z.object({
    baseline: evidence.nullish(),
    acceptance_register: evidence.nullish(),
    history: history.nullish(),
    no_due_evidence: evidence.nullish(),
    critical_weight: count,
    normal_weight: count,
    total_weight: count.nullish(),
    on_time_weight: count.nullish(),
    uncapped_score: score.nullish(),
    deliverables: z
      .array(
        z.object({
          id: text,
          critical: z.boolean(),
          due: dated.nullish(),
          forecast_acceptance: dated.nullish(),
          actual_acceptance: dated.nullish(),
          comparison_basis: basis.nullish(),
          delay_days: count.nullish(),
          weight: count.nullish(),
        }),
      )
      .default([]),
  }),
});
const contract = common.extend({
  inputs: z.object({
    approved_contract: evidence.nullish(),
    history: history.nullish(),
    critical_weight: count,
    normal_weight: count,
    compliant_weight: count.nullish(),
    total_weight: count.nullish(),
    uncapped_score: score.nullish(),
    controls: z
      .array(
        z.object({
          id: text,
          outcome: z.enum([
            "pass",
            "fail",
            "verified_absent",
            "unknown",
            "not_applicable",
          ]),
          critical: z.boolean().nullish(),
          evidence: z.array(evidence).default([]),
        }),
      )
      .default([]),
  }),
});
const b10 = z.object({
  cutoff: z.iso.datetime({ offset: true }),
  schedule,
  cost,
  deliverables,
  contract_v1: contract,
});
const envelope = z.object({ b10: b10.nullish() });

const dateLabel = new Intl.DateTimeFormat("es-ES", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  timeZone: "UTC",
});
const percent = new Intl.NumberFormat("es-ES", {
  style: "percent",
  maximumFractionDigits: 2,
});
const CAP_LIMIT = {
  late_critical_deliverable: 59,
  critical_contract_failure: 39,
} as const;
const CAP_LABEL = {
  late_critical_deliverable: "Tope por un entregable crítico fuera de plazo",
  critical_contract_failure: "Tope por una condición crítica incumplida",
};

function location(
  label: string,
  input: z.infer<typeof evidence> | null | undefined,
): AuditRow[] {
  return input
    ? [
        {
          label,
          value:
            buyerText(input.locator) ?? "Referencia documental no disponible",
        },
      ]
    : [];
}

function revisionRows(
  input: z.infer<typeof history> | null | undefined,
): AuditRow[] {
  return [
    ...location("Referencia original", input?.original),
    ...location("Cambio contractual aprobado", input?.contractual_change),
    ...location(
      "Replanificación interna (no modifica el contrato)",
      input?.internal_replan,
    ),
  ];
}

function dateRow(
  label: string,
  value: z.infer<typeof dated> | null | undefined,
  reference = buyerText(value?.source.locator),
): AuditRow[] {
  return value
    ? [
        {
          label,
          value: [dateLabel.format(new Date(value.date)), reference]
            .filter(Boolean)
            .join(" · "),
        },
      ]
    : [];
}

function quantity(
  label: string,
  value: number | null | undefined,
  unit = "",
): AuditRow[] {
  return value == null ? [] : [{ label, value: `${value}${unit}` }];
}

function dateComparison(
  label: string,
  contracted: z.infer<typeof dated> | null | undefined,
  observed: z.infer<typeof dated> | null | undefined,
  mode: z.infer<typeof basis> | null | undefined,
  delay: number | null | undefined,
): AuditRow[] {
  return [
    ...dateRow(`${label}: fecha contractual`, contracted),
    ...dateRow(
      `${label}: ${mode === "actual" ? "fecha real" : "fecha prevista"}`,
      observed,
    ),
    ...quantity(`${label}: retraso`, delay, " días"),
  ];
}

function scheduleRows(inputs: z.infer<typeof schedule>["inputs"]): AuditRow[] {
  return [
    ...quantity(
      "Mayor retraso considerado",
      inputs.largest_delay_days,
      " días",
    ),
    ...quantity(
      "Retraso que llevaría la puntuación a cero",
      inputs.largest_delay_days == null ? null : inputs.delay_threshold_days,
      " días",
    ),
    ...location("Cronograma de referencia aprobado", inputs.approved_baseline),
    ...revisionRows(inputs.history),
    ...inputs.milestones.flatMap((item) => {
      const title = buyerText(item.milestone_title);
      const label =
        title ??
        (item.id === inputs.completion_milestone_id
          ? "Fin del contrato"
          : "Hito contractual (sin nombre disponible)");
      const clause = buyerText(item.clause_reference?.number);
      const activity = buyerText(item.activity_code);
      const contracted = item.due?.source ?? item.relative_contract_source;
      const ref = item.clause_reference;
      const pages =
        ref && clause
          ? `p. ${ref.page}${ref.page_end === ref.page ? "" : `–${ref.page_end}`}`
          : item.clause_reference_missing_reason
            ? undefined
            : contracted?.locator.match(/^p\. \d+(?:[–-]\d+)?\b/)?.[0];
      const contractReference = [
        clause ? `Cláusula ${clause}` : undefined,
        pages,
      ]
        .filter(Boolean)
        .join(" · ");
      const observed =
        item.comparison_basis === "actual" ? item.actual : item.forecast;
      const activityReference = [
        activity ? `Actividad: ${activity}` : undefined,
        buyerText(observed?.source.locator),
      ]
        .filter(Boolean)
        .join(" · ");
      const missing = [
        ...new Set(
          [
            title ? null : item.milestone_title_missing_reason,
            clause ? null : item.clause_reference_missing_reason,
            activity || item.exclusion_reason
              ? null
              : item.activity_code_missing_reason,
          ].filter((reason) => reason != null),
        ),
      ];
      const notes = missing.length
        ? [
            {
              label: `${label}: datos no disponibles`,
              value: missing
                .map((reason) => missingReferenceLabel[reason])
                .join(" "),
            },
          ]
        : [];
      return item.exclusion_reason
        ? [
            {
              label: `${label}: excluido del cálculo`,
              value: item.exclusion_reason,
            },
            ...(contractReference
              ? [
                  {
                    label: `${label}: fuente contractual`,
                    value: contractReference,
                  },
                ]
              : []),
            ...notes,
          ]
        : [
            ...notes,
            ...dateRow(
              `${label}: fecha contractual`,
              item.due,
              contractReference,
            ),
            ...dateRow(
              `${label}: ${item.comparison_basis === "actual" ? "fecha real" : "fecha prevista"}`,
              observed,
              activityReference,
            ),
            ...quantity(`${label}: retraso`, item.delay_days, " días"),
          ];
    }),
  ];
}

function formatMoney(value: `${number}`, currency: string) {
  return new Intl.NumberFormat("es-ES", { style: "currency", currency }).format(
    value,
  );
}

function amountRow(
  label: string,
  input: z.infer<typeof amount> | null | undefined,
): AuditRow[] {
  if (!input) return [];
  // Intl accepts decimal strings as-is; do not go through a binary floating-point number.
  const formatted = formatMoney(input.amount, input.currency);
  return [
    { label, value: formatted },
    {
      label: `Origen: ${label.toLocaleLowerCase("es-ES")}`,
      value: input.source.locator,
    },
  ];
}

function comparableCost(inputs: z.infer<typeof cost>["inputs"]) {
  return (
    !inputs.partial &&
    inputs.exclusions.length === 0 &&
    inputs.totals_complete &&
    inputs.scope_reconciled &&
    inputs.tax_basis_matches &&
    !inputs.mixed_currencies &&
    inputs.contracted != null &&
    inputs.forecast != null &&
    inputs.contracted.currency === inputs.forecast.currency &&
    !inputs.contracted.amount.startsWith("-") &&
    /[1-9]/.test(inputs.contracted.amount)
  );
}

function costRows(result: z.infer<typeof cost>): AuditRow[] {
  const { inputs, reason_code, score: costScore } = result;
  const partial = inputs.partial || inputs.exclusions.length > 0;
  const label =
    reason_code === "budget_total_incomplete" && partial
      ? "Parcial"
      : "No comparable";
  const contractedLabel =
    partial && costScore === null
      ? "Importe contratado observado"
      : "Presupuesto contratado";
  const forecastLabel =
    partial && costScore === null
      ? "Importe de previsión observado"
      : "Previsión al cierre";
  return [
    ...(costScore === null
      ? [{ label: "Estado de la comparación", value: label }]
      : []),
    ...amountRow(
      costScore == null ? `${contractedLabel} (sin comparar)` : contractedLabel,
      inputs.contracted,
    ),
    ...amountRow(
      costScore == null ? `${forecastLabel} (sin comparar)` : forecastLabel,
      inputs.forecast,
    ),
    ...(!inputs.contracted
      ? location("Origen del importe contratado", inputs.contracted_source)
      : []),
    ...(!inputs.forecast
      ? location("Origen de la previsión", inputs.forecast_source)
      : []),
    ...(costScore != null && inputs.deviation_ratio != null
      ? [
          {
            label: inputs.deviation_ratio.startsWith("-")
              ? "Ahorro previsto"
              : "Sobrecoste previsto",
            value: percent.format(
              inputs.deviation_ratio.replace(/^-/, "") as `${number}`,
            ),
          },
          {
            label: "Sobrecoste que llevaría la puntuación a cero",
            value: percent.format(inputs.overrun_threshold),
          },
        ]
      : []),
    ...revisionRows(inputs.history),
    ...(costScore === null
      ? []
      : inputs.lines.flatMap((line, index) => {
          if (
            !line.contracted ||
            !line.forecast ||
            line.deviation_amount == null ||
            line.contracted.currency !== line.forecast.currency
          )
            return [];
          const code = buyerText(line.item_code);
          const change = formatMoney(
            line.deviation_amount,
            line.contracted.currency,
          );
          return [
            {
              label: code
                ? `Partida ${code} · diferencia`
                : `Diferencia de partida (${index + 1})`,
              value: [
                change,
                buyerText(line.contracted.source.locator),
                buyerText(line.forecast.source.locator),
                !code && line.item_code_missing_reason
                  ? missingReferenceLabel[line.item_code_missing_reason]
                  : undefined,
              ]
                .filter(Boolean)
                .join(" · "),
            },
          ];
        })),
    ...inputs.exclusions.map((item, index) => ({
      label: `Exclusión ${index + 1} · ${item.side === "contracted" ? "Contratado" : "Previsión"}`,
      value: `${item.scope === "sheet" ? "Hoja" : "Partida"}${item.item_code ? ` ${item.item_code}` : ""} · ${item.sheet} (${item.locator}). ${item.reason_text}`,
    })),
  ];
}

function deliverableRows(
  inputs: z.infer<typeof deliverables>["inputs"],
): AuditRow[] {
  return [
    ...(inputs.on_time_weight != null && inputs.total_weight != null
      ? [
          {
            label: "Peso de los entregables a tiempo",
            value: `${inputs.on_time_weight} de ${inputs.total_weight}`,
          },
        ]
      : []),
    ...quantity(
      "Peso de cada entregable crítico",
      inputs.total_weight == null ? null : inputs.critical_weight,
    ),
    ...quantity(
      "Peso de cada entregable normal",
      inputs.total_weight == null ? null : inputs.normal_weight,
    ),
    ...quantity("Puntuación antes del tope", inputs.uncapped_score),
    ...location("Matriz contractual", inputs.baseline),
    ...location("Registro de aceptación", inputs.acceptance_register),
    ...location(
      "Prueba de que no hay entregables exigibles",
      inputs.no_due_evidence,
    ),
    ...revisionRows(inputs.history),
    ...inputs.deliverables.flatMap((item, index) =>
      dateComparison(
        `Entregable ${index + 1}${item.critical ? " (crítico)" : ""}`,
        item.due,
        item.comparison_basis === "actual"
          ? item.actual_acceptance
          : item.forecast_acceptance,
        item.comparison_basis,
        item.delay_days,
      ),
    ),
  ];
}

function contractRows(inputs: z.infer<typeof contract>["inputs"]): AuditRow[] {
  const failureLocations = inputs.controls
    .filter(
      ({ critical, outcome }) =>
        critical && (outcome === "fail" || outcome === "verified_absent"),
    )
    .flatMap(({ evidence: links }) =>
      links.flatMap(({ locator }) => {
        const reference = buyerText(locator);
        return reference ? [reference] : [];
      }),
    );
  return [
    ...location("Documento revisado", inputs.approved_contract),
    ...(inputs.compliant_weight != null && inputs.total_weight != null
      ? [
          {
            label: "Peso de las condiciones cumplidas",
            value: `${inputs.compliant_weight} de ${inputs.total_weight}`,
          },
        ]
      : []),
    ...quantity("Puntuación antes del tope", inputs.uncapped_score),
    ...(failureLocations.length > 0
      ? [
          {
            label: "Dónde se comprobó el incumplimiento",
            value: [...new Set(failureLocations)].join(", "),
          },
        ]
      : []),
    ...revisionRows(inputs.history),
  ];
}

function resultBand(value: number): ScoredBand {
  if (value >= 80) return "healthy";
  if (value >= 60) return "watch";
  return value >= 40 ? "at_risk" : "critical";
}

function card(
  result: z.infer<typeof common>,
  inputs: AuditRow[],
  options: {
    projectId: string;
    scoredReason: z.infer<typeof reasonCode>;
    notApplicableEvidence?: boolean;
    coverage?: "partial";
    allowedCap?: keyof typeof CAP_LIMIT;
    uncappedScore?: number | null;
  },
): DisplayCard | null {
  const reason =
    buyerText(result.reason_text) ??
    "No hay detalle verificable para esta dimensión.";
  const details = {
    inputs,
    coverage: options.coverage,
    confidence:
      result.confidence === "verified" ? "verificada" : "insuficiente",
    caps: result.caps_applied.map(({ code, limit }) => ({
      label: CAP_LABEL[code],
      value: `${limit} puntos`,
    })),
  };
  const receivedScore = result.score;
  if (receivedScore !== null) {
    const band = resultBand(receivedScore);
    if (
      band !== result.band ||
      result.reason_code !== options.scoredReason ||
      result.confidence !== "verified" ||
      result.caps_applied.length > 1 ||
      result.caps_applied.some(
        ({ code, limit }) =>
          code !== options.allowedCap ||
          limit !== CAP_LIMIT[code] ||
          receivedScore > limit,
      ) ||
      (options.uncappedScore != null &&
        options.uncappedScore > receivedScore &&
        result.caps_applied.length === 0)
    )
      return null;
    return { score: receivedScore, band: result.band, reason, ...details };
  }
  if (
    result.band !== "no_data" ||
    result.caps_applied.length > 0 ||
    result.reason_code.endsWith("_scored")
  )
    return null;
  if (
    options.notApplicableEvidence &&
    (result.reason_code === "deliverables_none_due" ||
      result.reason_code === "contract_controls_none_apply")
  ) {
    return {
      score: null,
      band: "not_applicable",
      reason,
      actionUnavailable: "No hace falta corregir esta dimensión.",
      ...details,
    };
  }
  if (
    result.reason_code === "schedule_missing" ||
    result.reason_code === "contract_missing"
  ) {
    return {
      score: null,
      band: "no_data",
      reason,
      action: {
        label: "Ir a Documentos",
        href: `/projects/${encodeURIComponent(options.projectId)}/documents`,
      },
      ...details,
    };
  }
  return {
    score: null,
    band: "no_data",
    reason,
    actionUnavailable:
      result.reason_code === "deliverables_missing"
        ? "Aún no hay un lugar en C2Pro para incorporar el registro de aceptación."
        : "No hay una acción para resolverlo desde esta pestaña.",
    ...details,
  };
}

export type ProjectB10View =
  | { kind: "absent" }
  | { kind: "invalid" }
  | { kind: "ready"; cards: B10DimensionCards };

/** Accepts the additive field of a real Health response without casting the generated v0 client. */
export function projectHealthB10(
  response: unknown,
  projectId: string,
): ProjectB10View {
  if (response == null) return { kind: "absent" };
  const parsed = envelope.safeParse(response);
  if (!parsed.success) return { kind: "invalid" };
  const payload = parsed.data.b10;
  if (!payload) return { kind: "absent" };
  if (payload.cost.score !== null && !comparableCost(payload.cost.inputs))
    return { kind: "invalid" };
  const scheduleInputs = payload.schedule.inputs;
  const excluded = scheduleInputs.milestones.filter(
    (row) => row.exclusion_reason,
  );
  if (
    excluded.some(
      (row) =>
        !row.relative_contract_source ||
        row.due ||
        row.delay_days != null ||
        row.comparison_basis ||
        row.forecast ||
        row.actual ||
        row.id === scheduleInputs.completion_milestone_id,
    ) ||
    (payload.schedule.score !== null &&
      ((scheduleInputs.coverage === "partial") !== excluded.length > 0 ||
        scheduleInputs.coverage === "insufficient"))
  )
    return { kind: "invalid" };
  const plan = card(payload.schedule, scheduleRows(payload.schedule.inputs), {
    projectId,
    scoredReason: "schedule_scored",
    coverage: scheduleInputs.coverage === "partial" ? "partial" : undefined,
  });
  const budget = card(payload.cost, costRows(payload.cost), {
    projectId,
    scoredReason: "cost_scored",
  });
  const register = card(
    payload.deliverables,
    deliverableRows(payload.deliverables.inputs),
    {
      projectId,
      scoredReason: "deliverables_scored",
      allowedCap: "late_critical_deliverable",
      uncappedScore: payload.deliverables.inputs.uncapped_score,
      notApplicableEvidence: Boolean(
        payload.deliverables.inputs.no_due_evidence,
      ),
    },
  );
  const terms = card(
    payload.contract_v1,
    contractRows(payload.contract_v1.inputs),
    {
      projectId,
      scoredReason: "contract_scored",
      allowedCap: "critical_contract_failure",
      uncappedScore: payload.contract_v1.inputs.uncapped_score,
      notApplicableEvidence: Boolean(
        payload.contract_v1.inputs.approved_contract &&
        payload.contract_v1.inputs.controls.length > 0 &&
        payload.contract_v1.inputs.controls.every(
          (control) =>
            control.outcome === "not_applicable" && control.evidence.length > 0,
        ),
      ),
    },
  );
  if (!plan || !budget || !register || !terms) return { kind: "invalid" };
  return {
    kind: "ready",
    cards: {
      schedule: plan,
      cost: budget,
      deliverables: register,
      contract: terms,
    },
  };
}
