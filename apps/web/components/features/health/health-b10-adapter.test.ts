/** Test Suite ID: TS-WEB-JV1-T4-HEALTH */
import { describe, expect, it } from "vitest";
import { b10 } from "@/src/tests/browser/jv1-health-b10/t3-mixed-example.json";
import { projectHealthB10 } from "./health-b10-adapter";

const projectId = "sintético nuevo";
const adapt = (value: unknown) => projectHealthB10({ b10: value }, projectId);

function ready(value: unknown = b10) {
  const result = adapt(value);
  if (result.kind !== "ready")
    throw new Error(`Expected ready, got ${result.kind}`);
  return result.cards;
}

const cost = b10.cost;
const costNull = {
  ...cost,
  score: null,
  band: "no_data",
  confidence: "insufficient",
};
const partialCost = {
  ...costNull,
  reason_code: "budget_total_incomplete",
  reason_text: "La comparación es parcial. Revisa las partidas excluidas.",
  inputs: {
    ...cost.inputs,
    partial: true,
    totals_complete: false,
    exclusions: [
      {
        side: "forecast",
        scope: "row",
        sheet: "Obra",
        locator: "Obra!F10",
        item_code: "1.2",
        reason: "fixture",
        reason_text: "Falta el importe de la partida.",
      },
    ],
  },
};

describe("T3 2a164bb9 a tarjetas de Salud", () => {
  it("preserva la versión anterior sin B10, pero descarta una ampliación ilegible", () => {
    expect(projectHealthB10({ dimensions: [] }, projectId)).toEqual({
      kind: "absent",
    });
    expect(adapt(null)).toEqual({ kind: "absent" });
    expect(adapt({ schedule: b10.schedule })).toEqual({ kind: "invalid" });
    expect(
      adapt({ ...b10, schedule: { ...b10.schedule, score: 1e6 } }),
    ).toEqual({ kind: "invalid" });
    expect(adapt({ ...b10, cost: { ...cost, band: "healthy" } })).toEqual({
      kind: "invalid",
    });
  });

  it("rechaza puntuaciones por encima de los topes declarados y topes inconsistentes", () => {
    const terms = b10.contract_v1;
    for (const broken of [
      { ...terms, score: 40, band: "at_risk" },
      { ...terms, caps_applied: [] },
      { ...terms, caps_applied: [{ ...terms.caps_applied[0], limit: 40 }] },
    ])
      expect(adapt({ ...b10, contract_v1: broken })).toEqual({
        kind: "invalid",
      });
    const register = {
      ...b10.deliverables,
      score: 60,
      band: "watch",
      confidence: "verified",
      reason_code: "deliverables_scored",
      inputs: { ...b10.deliverables.inputs, uncapped_score: 75 },
      caps_applied: [
        { code: "late_critical_deliverable", limit: 59, evidence_ids: ["E1"] },
      ],
    };
    expect(adapt({ ...b10, deliverables: register })).toEqual({
      kind: "invalid",
    });
  });

  it("mantiene la puntuación con cobertura parcial y justifica el hito relativo", () => {
    const relative = {
      id: "relative",
      due: null,
      relative_contract_source: b10.schedule.inputs.milestones[0].due!.source,
      exclusion_reason: "Plazo sin fecha fija: depende de un hito",
    };
    const schedule = {
      ...b10.schedule,
      inputs: {
        ...b10.schedule.inputs,
        coverage: "partial",
        milestones: [...b10.schedule.inputs.milestones, relative],
      },
    };
    expect(ready({ ...b10, schedule }).schedule).toMatchObject({
      score: 70,
      coverage: "partial",
    });
    expect(
      adapt({
        ...b10,
        schedule: {
          ...schedule,
          inputs: { ...schedule.inputs, coverage: "complete" },
        },
      }),
    ).toEqual({ kind: "invalid" });
  });

  it("usa el ejemplo exacto con confianza aparte, importes, localizadores y tope de Contrato", () => {
    const cards = ready();
    expect(cards.schedule).toMatchObject({
      score: 70,
      band: "watch",
      confidence: "verificada",
    });
    expect(cards.schedule.inputs).toContainEqual({
      label: "Mayor retraso considerado",
      value: "9 días",
    });
    expect(cards.cost.inputs).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          label: "Presupuesto contratado",
          value: expect.stringContaining("100,00"),
        }),
        {
          label: "Sobrecoste previsto",
          value: expect.stringMatching(/^6\s%$/),
        },
      ]),
    );
    expect(cards.contract.caps).toContainEqual({
      label: "Tope por una condición crítica incumplida",
      value: "39 puntos",
    });
    expect(cards.deliverables).toMatchObject({
      score: null,
      band: "no_data",
      confidence: "insuficiente",
    });
    expect(cards.deliverables).not.toHaveProperty("action");
  });

  it("distingue presupuesto parcial de falta de previsión y no publica un sobrecoste de subtotales", () => {
    const partial = ready({ ...b10, cost: partialCost }).cost;
    expect(partial).toMatchObject({
      score: null,
      reason: partialCost.reason_text,
    });
    expect(partial.inputs).toEqual(
      expect.arrayContaining([
        { label: "Estado de la comparación", value: "Parcial" },
        expect.objectContaining({
          value: expect.stringContaining("Falta el importe de la partida."),
        }),
      ]),
    );
    expect(
      partial.inputs.some(({ label }) => label === "Sobrecoste previsto"),
    ).toBe(false);
    expect(
      partial.inputs.some(({ label }) => label === "Previsión al cierre"),
    ).toBe(false);
    expect(
      adapt({
        ...b10,
        cost: {
          ...partialCost,
          score: 40,
          band: "at_risk",
          confidence: "verified",
          reason_code: "cost_scored",
        },
      }),
    ).toEqual({ kind: "invalid" });

    const reason_text =
      "No comparable: falta la previsión. Incorpora un importe válido.";
    const missing = ready({
      ...b10,
      cost: {
        ...partialCost,
        reason_text,
        reason_code: "budget_forecast_missing",
        inputs: { ...partialCost.inputs, forecast: null },
      },
    }).cost;
    expect(missing).toMatchObject({ score: null, reason: reason_text });
    expect(missing.inputs).toContainEqual({
      label: "Estado de la comparación",
      value: "No comparable",
    });
  });

  it("no hace conversión de moneda ni presenta diferencias si el origen no es comparable", () => {
    const reason_text = "No comparable: monedas distintas";
    const card = ready({
      ...b10,
      cost: {
        ...costNull,
        reason_code: "budget_currency_mismatch",
        reason_text,
        inputs: {
          ...cost.inputs,
          forecast: { ...cost.inputs.forecast, currency: "USD" },
        },
      },
    }).cost;
    expect(card).toMatchObject({ score: null, reason: reason_text });
    expect(
      card.inputs.some(({ label }) => label === "Sobrecoste previsto"),
    ).toBe(false);
    expect(card.inputs).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          label: "Previsión al cierre (sin comparar)",
          value: expect.stringContaining("US$"),
        }),
      ]),
    );
  });

  it("no muestra una cifra vencida, distingue No aplicable y solo lleva a una ruta verificada", () => {
    const cards = ready({
      ...b10,
      schedule: {
        ...b10.schedule,
        score: null,
        band: "no_data",
        confidence: "insufficient",
        reason_code: "schedule_missing",
        reason_text: "Sube un cronograma.",
      },
      deliverables: {
        ...b10.deliverables,
        reason_code: "deliverables_none_due",
        reason_text: "No hay entregables exigibles.",
        inputs: {
          ...b10.deliverables.inputs,
          no_due_evidence: b10.schedule.inputs.approved_baseline,
        },
      },
    });
    expect(cards.schedule).toMatchObject({
      score: null,
      action: { href: "/projects/sint%C3%A9tico%20nuevo/documents" },
    });
    expect(cards.deliverables).toMatchObject({
      score: null,
      band: "not_applicable",
    });
    expect(cards.deliverables).not.toHaveProperty("action");
    const expired = ready({
      ...b10,
      schedule: {
        ...b10.schedule,
        score: null,
        band: "no_data",
        confidence: "insufficient",
        reason_code: "forecast_expired",
        reason_text: "Previsión caducada.",
      },
    });
    expect(expired.schedule).toMatchObject({
      score: null,
      reason: "Previsión caducada.",
    });
    expect(expired.schedule).not.toHaveProperty("action");
  });
  it("explica la fecha de aceptación real y el tope de un entregable crítico tardío", () => {
    const milestone = b10.schedule.inputs.milestones[0];
    const evidence = milestone.due.source;
    const cards = ready({
      ...b10,
      schedule: {
        ...b10.schedule,
        score: 100,
        band: "healthy",
        inputs: {
          ...b10.schedule.inputs,
          largest_delay_days: 0,
          milestones: [
            {
              ...milestone,
              forecast: null,
              actual: milestone.due,
              comparison_basis: "actual",
              delay_days: 0,
            },
          ],
          history: { original: evidence, internal_replan: evidence },
        },
      },
      deliverables: {
        ...b10.deliverables,
        score: 59,
        band: "at_risk",
        confidence: "verified",
        reason_code: "deliverables_scored",
        reason_text: "Un entregable crítico se aceptó tarde.",
        inputs: {
          ...b10.deliverables.inputs,
          baseline: evidence,
          acceptance_register: evidence,
          complete: true,
          on_time_weight: 7,
          total_weight: 10,
          uncapped_score: 70,
          deliverables: [
            {
              id: "E1",
              critical: true,
              due: milestone.due,
              actual_acceptance: milestone.forecast,
              comparison_basis: "actual",
              delay_days: 9,
              weight: 3,
            },
          ],
        },
        caps_applied: [
          {
            code: "late_critical_deliverable",
            limit: 59,
            evidence_ids: ["E1"],
          },
        ],
      },
    });
    expect(
      cards.schedule.inputs.some(
        ({ label }) => label === "Fin del contrato: fecha real",
      ),
    ).toBe(true);
    expect(
      cards.schedule.inputs.some(({ label }) =>
        label.includes("no modifica el contrato"),
      ),
    ).toBe(true);
    expect(cards.deliverables.inputs).toContainEqual({
      label: "Peso de los entregables a tiempo",
      value: "7 de 10",
    });
    expect(
      cards.deliverables.inputs.some(
        ({ label }) => label === "Entregable 1 (crítico): fecha real",
      ),
    ).toBe(true);
    expect(cards.deliverables.caps).toContainEqual({
      label: "Tope por un entregable crítico fuera de plazo",
      value: "59 puntos",
    });
  });

  it("usa ubicaciones de ausencia contractual verificada y exige evidencia para No aplicable", () => {
    const terms = b10.contract_v1;
    const checked = terms.inputs.controls.map((entry) =>
      entry.outcome === "fail"
        ? { ...entry, outcome: "verified_absent" }
        : entry,
    );
    const absent = ready({
      ...b10,
      contract_v1: { ...terms, inputs: { ...terms.inputs, controls: checked } },
    }).contract;
    expect(absent.inputs).toContainEqual({
      label: "Dónde se comprobó el incumplimiento",
      value: "Anexo: EPC-05",
    });
    const notApplicable = {
      ...terms,
      score: null,
      band: "no_data",
      caps_applied: [],
      reason_code: "contract_controls_none_apply",
      reason_text: "No se aplican condiciones del catálogo.",
    };
    expect(
      ready({
        ...b10,
        contract_v1: {
          ...notApplicable,
          inputs: { ...terms.inputs, controls: [] },
        },
      }).contract.band,
    ).toBe("no_data");
    const evidenced = terms.inputs.controls.filter(
      (entry) => entry.outcome === "not_applicable",
    );
    expect(
      ready({
        ...b10,
        contract_v1: {
          ...notApplicable,
          inputs: { ...terms.inputs, controls: evidenced },
        },
      }).contract.band,
    ).toBe("not_applicable");
  });

  it("no oculta diferencias por partida comparables ni redondea céntimos de importes grandes por pasar a binario", () => {
    const larger = { ...cost.inputs.contracted, amount: "9007199254740993.13" };
    const card = ready({
      ...b10,
      cost: { ...cost, inputs: { ...cost.inputs, contracted: larger } },
    }).cost;
    expect(card.inputs).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          label: "Presupuesto contratado",
          value: expect.stringContaining("9.007.199.254.740.993,13"),
        }),
        expect.objectContaining({
          label: "Diferencia de partida (1)",
          value: expect.stringContaining("6,00"),
        }),
      ]),
    );
  });
});
