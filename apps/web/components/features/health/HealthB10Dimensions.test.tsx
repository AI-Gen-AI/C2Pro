/** Test Suite ID: TS-WEB-JV1-T4-HEALTH */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import {
  HealthB10Dimensions,
  type B10DimensionCards,
} from "./HealthB10Dimensions";

const dimensions: B10DimensionCards = {
  schedule: {
    score: null,
    band: "no_data",
    reason: "No hay un cronograma con fechas de fin por hito.",
    action: { label: "Ir a Documentos", href: "/projects/sintetico/documents" },
    inputs: [],
    caps: [],
  },
  cost: {
    score: 40,
    band: "at_risk",
    confidence: "90 %",
    inputs: [
      { label: "Presupuesto contratado", value: "10.000.000 €" },
      { label: "Previsión al cierre", value: "10.600.000 €" },
    ],
    caps: [],
  },
  deliverables: {
    score: 59,
    band: "at_risk",
    inputs: [{ label: "Puntos de los entregables a tiempo", value: "7 de 10" }],
    caps: [
      {
        label: "Tope por un entregable crítico fuera de plazo",
        value: "59 puntos",
      },
    ],
  },
  contract: {
    score: 39,
    band: "critical",
    inputs: [
      { label: "Puntos de las condiciones cumplidas", value: "7 de 10" },
    ],
    caps: [
      {
        label: "Tope por una condición crítica incumplida",
        value: "39 puntos",
      },
    ],
  },
};

const card = (name: string) => within(screen.getByRole("article", { name }));

function mount(overrides: Partial<B10DimensionCards> = {}) {
  return render(
    <HealthB10Dimensions dimensions={{ ...dimensions, ...overrides }} />,
  );
}

describe("Salud B10", () => {
  it("muestra las cuatro tarjetas en orden, sin confundir la confianza con la puntuación", () => {
    mount();
    expect(
      screen
        .getAllByRole("article")
        .map((element) => element.getAttribute("aria-label")),
    ).toEqual(["Plazo", "Coste", "Entregables", "Contrato"]);
    expect(card("Coste").getByText("40")).toBeInTheDocument();
    expect(card("Coste").getByText("En riesgo")).toBeInTheDocument();
    expect(
      card("Coste").getByText("Confianza en los datos: 90 %"),
    ).toBeInTheDocument();
    expect(card("Contrato").getByText("Crítico")).toBeInTheDocument();
  });

  it("explica la ausencia de un dato, sin mostrar un cero ni una puntuación anterior", () => {
    mount();
    const schedule = card("Plazo");
    expect(schedule.getByText("Sin datos")).toBeVisible();
    expect(schedule.getByText("Sin puntuación")).toBeVisible();
    expect(
      schedule.getByText("No hay un cronograma con fechas de fin por hito."),
    ).toBeVisible();
    expect(schedule.queryByText("/ 100")).not.toBeInTheDocument();
    expect(
      schedule.getByRole("link", { name: "Ir a Documentos" }),
    ).toHaveAttribute("href", "/projects/sintetico/documents");
  });

  it("distingue un cero calculado y un no aplicable con evidencia", () => {
    mount({
      cost: { ...dimensions.cost, score: 0, band: "critical" },
      deliverables: {
        inputs: [],
        caps: [],
        score: null,
        band: "not_applicable",
        reason:
          "El registro confirma que no hay entregables exigibles en este periodo.",
        action: {
          label: "Ver documentos",
          href: "/projects/sintetico/documents",
        },
      },
    });
    expect(card("Coste").getByText("0")).toBeVisible();
    expect(card("Entregables").getByText("No aplicable")).toBeVisible();
    expect(card("Entregables").queryByText("0")).not.toBeInTheDocument();
  });

  it("no enlaza a una acción inexistente para un registro de aceptación", () => {
    mount({
      deliverables: {
        score: null,
        band: "no_data",
        reason: "Incorpora el registro de aceptación.",
        actionUnavailable: "Esta acción aún no está disponible en C2Pro.",
        inputs: [],
        caps: [],
      },
    });
    expect(
      card("Entregables").getByText("Incorpora el registro de aceptación."),
    ).toBeVisible();
    expect(
      card("Entregables").getByText(
        "Esta acción aún no está disponible en C2Pro.",
      ),
    ).toBeVisible();
    expect(card("Entregables").queryByRole("link")).not.toBeInTheDocument();
  });

  it("mantiene el motivo de no comparabilidad y muestra una puntuación sana cuando sí hay datos", () => {
    mount({
      schedule: { score: 100, band: "healthy", inputs: [], caps: [] },
      cost: {
        score: null,
        band: "no_data",
        reason: "No comparable: monedas distintas",
        action: {
          label: "Ver presupuestos",
          href: "/projects/sintetico/budget",
        },
        inputs: [{ label: "Moneda de la previsión", value: "USD" }],
        caps: [],
      },
    });
    expect(card("Plazo").getByText("Sano")).toBeVisible();
    expect(
      card("Coste").getByText("No comparable: monedas distintas"),
    ).toBeVisible();
    expect(
      card("Coste").getByRole("link", { name: "Ver presupuestos" }),
    ).toBeVisible();
  });

  it("muestra datos y topes al abrir el detalle y conserva la banda en un borde", async () => {
    mount({ cost: { ...dimensions.cost, score: 79.999, band: "watch" } });
    const user = userEvent.setup();
    const deliverables = card("Entregables");
    const disclosure = deliverables.getByText("¿Por qué esta puntuación?");
    expect(disclosure.closest("details")).not.toHaveAttribute("open");
    await user.click(disclosure);
    expect(disclosure.closest("details")).toHaveAttribute("open");
    expect(deliverables.getByText("7 de 10")).toBeVisible();
    expect(deliverables.getByText("59 puntos")).toBeVisible();
    expect(card("Coste").getByText("79,99")).toBeVisible();
    expect(card("Coste").getByText("Vigilancia")).toBeVisible();
    await user.click(card("Coste").getByText("¿Por qué esta puntuación?"));
    expect(
      card("Coste").getByText("No se ha aplicado ningún tope."),
    ).toBeVisible();
    await user.click(card("Plazo").getByText("¿Por qué esta puntuación?"));
    expect(
      card("Plazo").getByText(
        "Todavía no hay datos comparables para el cálculo.",
      ),
    ).toBeVisible();
  });
});
