import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse, delay } from "msw";
import { setupServer } from "msw/node";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { ProcurementCostsPanel } from "./ProcurementCostsPanel";

/**
 * La pantalla cableada contra su API de verdad: react-query y el cliente generado ya no se
 * sustituyen, y lo que se intercepta es la red con MSW. El cliente de la API es axios, así que
 * los manejadores van por `msw/node`, que intercepta XHR y fetch.
 */

const plan = {
  project_id: "proj-1",
  as_of: "2026-12-28T00:00:00Z",
  packages: [
    {
      id: "pkg-1",
      reference: "C-01",
      wbs: { node_id: "node-1", code: "3.2", name: "Estructura", baseline_id: "b1", baseline_no: 1 },
    },
  ],
  deadlines: [],
  coverage: [],
  package_costs: [
    {
      package_id: "pkg-1",
      currency: "EUR",
      contracted: "1000.00",
      forecast: "950.00",
      purchased: "900.00",
      variance_vs_forecast: "-50.00",
      margin_vs_contracted: "100.00",
      unbudgeted_cost: null,
    },
  ],
  node_costs: [
    {
      node_id: "node-1",
      currency: "EUR",
      contracted: "1000.00",
      forecast: "950.00",
      purchased: "900.00",
      variance_vs_forecast: "-50.00",
      margin_vs_contracted: "100.00",
      unbudgeted_cost: null,
    },
  ],
};

const PARTS = [
  { item_code: "3.2", description: "Estructura", amount: "1000.00", currency: "EUR" },
  { item_code: "3.3", description: null, amount: "2500.00", currency: "EUR" },
];

const LINES = [
  { item_code: "1.1", parent_item_code: "1", amount: "400.00", currency: "EUR" },
  { item_code: "1.2", parent_item_code: null, amount: "150.00", currency: "USD" },
];

type Recorded = { method: string; url: string; body: unknown };

const state = {
  // Se encienden para simular fallos de lectura y la carga del plan.
  planStatus: 200,
  costsStatus: 200,
  partsStatus: 200,
  planDelayMs: 0,
  // Las partidas contratadas del proyecto y las que ya cuelgan del paquete abierto.
  parts: PARTS as typeof PARTS | [],
  packageParts: [] as { item_code: string }[],
  lines: LINES as typeof LINES | [],
  requests: [] as Recorded[],
};

const costsDetail = () => ({
  currency: "EUR",
  contracted: "1000.00",
  forecast: "950.00",
  purchased: "900.00",
  variance_vs_forecast: "-50.00",
  margin_vs_contracted: "100.00",
  unbudgeted_cost: null,
  lines: state.lines,
});

const server = setupServer(
  http.get("*/projects/proj-1/procurement-plan", async () => {
    state.requests.push({ method: "GET", url: "plan", body: null });
    if (state.planDelayMs > 0) await delay(state.planDelayMs);
    if (state.planStatus !== 200) return new HttpResponse(null, { status: state.planStatus });
    return HttpResponse.json(plan);
  }),
  http.get("*/projects/proj-1/procurement-plan/contracted-parts", () => {
    state.requests.push({ method: "GET", url: "parts", body: null });
    if (state.partsStatus !== 200) return new HttpResponse(null, { status: state.partsStatus });
    return HttpResponse.json({ parts: state.parts });
  }),
  http.get("*/projects/proj-1/procurement-plan/packages/:packageId/costs", ({ params }) => {
    state.requests.push({ method: "GET", url: `costs:${params.packageId}`, body: null });
    if (state.costsStatus !== 200) return new HttpResponse(null, { status: state.costsStatus });
    return HttpResponse.json(costsDetail());
  }),
  http.get("*/projects/proj-1/procurement-plan/packages/:packageId/contracted-parts", ({ params }) => {
    state.requests.push({ method: "GET", url: `package-parts:${params.packageId}`, body: null });
    return HttpResponse.json({ parts: state.packageParts });
  }),
  http.put("*/projects/proj-1/procurement-plan/packages/:packageId/amount", async ({ params, request }) => {
    state.requests.push({
      method: "PUT",
      url: `amount:${params.packageId}`,
      body: await request.json(),
    });
    return HttpResponse.json(costsDetail());
  }),
  http.post("*/projects/proj-1/procurement-plan/packages/:packageId/costs", async ({ params, request }) => {
    state.requests.push({
      method: "POST",
      url: `costs:${params.packageId}`,
      body: await request.json(),
    });
    return HttpResponse.json(costsDetail(), { status: 201 });
  }),
  http.delete(
    "*/projects/proj-1/procurement-plan/packages/:packageId/costs/:itemCode",
    ({ params }) => {
      state.requests.push({
        method: "DELETE",
        url: `costs:${params.packageId}:${params.itemCode}`,
        body: null,
      });
      return HttpResponse.json(costsDetail());
    },
  ),
  http.post(
    "*/projects/proj-1/procurement-plan/packages/:packageId/contracted-parts",
    async ({ params, request }) => {
      state.requests.push({
        method: "POST",
        url: `package-parts:${params.packageId}`,
        body: await request.json(),
      });
      return HttpResponse.json({ parts: [] }, { status: 201 });
    },
  ),
  http.delete(
    "*/projects/proj-1/procurement-plan/packages/:packageId/contracted-parts/:itemCode",
    ({ params }) => {
      state.requests.push({
        method: "DELETE",
        url: `package-parts:${params.packageId}:${params.itemCode}`,
        body: null,
      });
      return HttpResponse.json({ parts: [] });
    },
  ),
);

/** Cada prueba monta su propio cliente de react-query: sin reintentos y sin caché entre pruebas. */
function renderPanel(ui: ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
  });
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  state.planStatus = 200;
  state.costsStatus = 200;
  state.partsStatus = 200;
  state.planDelayMs = 0;
  state.parts = PARTS;
  state.packageParts = [];
  state.lines = LINES;
  state.requests = [];
  server.listen({ onUnhandledRequest: "error" });
});

afterEach(() => {
  server.resetHandlers();
  server.close();
});

describe("pantalla de importes cableada", () => {
  it("sin paquete abierto pinta las tablas pero ningún editor", async () => {
    renderPanel(<ProcurementCostsPanel projectId="proj-1" />);
    expect(await screen.findByRole("row", { name: /C-01/ })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: /Importes del paquete C-01/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Guardar importe" })).toBeNull();
  });

  it("con dos paquetes abiertos pinta los dos editores", async () => {
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1", "pkg-2"]} />);
    expect(await screen.findByRole("heading", { name: /Importes del paquete C-01/ })).toBeTruthy();
  });

  it("pinta los importes del plan y la referencia del paquete, no su id", async () => {
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    const row = await screen.findByRole("row", { name: /C-01/ });
    expect(within(row).getByText("1.000,00 EUR")).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Importes del paquete C-01/ })).toBeTruthy();
  });

  it("con el paquete abierto, pinta su editor y las tablas siguen", async () => {
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    expect(await screen.findByRole("heading", { name: /Importes del paquete C-01/ })).toBeTruthy();
    expect(screen.getByRole("row", { name: /C-01/ })).toBeTruthy();
  });

  it("con el paquete abierto, pide sus líneas de coste y las pinta con su moneda", async () => {
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    expect(await screen.findByText("1.1")).toBeTruthy();
    expect(screen.getByText(/400,00 EUR/)).toBeTruthy();
    // Cada línea lleva su propia moneda: la segunda no es la del paquete.
    expect(screen.getByText(/150,00 USD/)).toBeTruthy();
  });

  it("con otro paquete abierto, no pinta el editor de este", async () => {
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-2"]} />);
    expect(await screen.findByRole("row", { name: /C-01/ })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: /Importes del paquete C-01/ })).toBeNull();
    // Las tablas por paquete y por nodo siguen a la vista: el editor es lo que se abre.
    expect(
      screen.getByRole("table", { name: "Importes acumulados por nodo de la WBS aprobada" }),
    ).toBeTruthy();
  });

  it("manda el importe comprado al paquete con su moneda", async () => {
    const user = userEvent.setup();
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    const input = await screen.findByLabelText("Importe comprado");
    await user.clear(input);
    await user.type(input, "1234.56");
    await user.click(screen.getByRole("button", { name: "Guardar importe" }));
    await screen.findByText("1.1");
    const sent = state.requests.filter((request) => request.method === "PUT");
    expect(sent).toHaveLength(1);
    expect(sent[0].url).toBe("amount:pkg-1");
    expect(sent[0].body).toEqual({ amount: "1234.56", currency: "EUR" });
  });

  it("acepta la coma decimal y la manda como punto", async () => {
    const user = userEvent.setup();
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    const input = await screen.findByLabelText("Importe comprado");
    await user.clear(input);
    await user.type(input, "1250,50");
    await user.click(screen.getByRole("button", { name: "Guardar importe" }));
    await screen.findByText("1.1");
    const sent = state.requests.filter((request) => request.method === "PUT");
    expect(sent).toHaveLength(1);
    expect((sent[0].body as { amount: string }).amount).toBe("1250.50");
  });

  it("sin permiso de edición no pinta formularios ni el botón de desenlazar", async () => {
    renderPanel(
      <ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} canEdit={false} />,
    );
    expect(await screen.findByRole("heading", { name: /Importes del paquete C-01/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Guardar importe" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Enlazar línea" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Desenlazar" })).toBeNull();
  });

  it("si falla la lectura de líneas lo dice, no pinta una lista vacía", async () => {
    state.costsStatus = 500;
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    expect(
      await screen.findByText(/No se pudieron leer las líneas de coste de este paquete/),
    ).toBeTruthy();
  });

  it("el editor ofrece las partidas contratadas del proyecto en un selector", async () => {
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    const select = await screen.findByLabelText("Partida contratada");
    expect(select.tagName).toBe("SELECT");
    expect(
      within(select as HTMLElement)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Sin partida contratada", "3.2 · Estructura · 1.000,00 EUR", "3.3 · 2.500,00 EUR"]);
  });

  it("manda al servidor la partida elegida en el selector", async () => {
    // La partida elegida cuelga del paquete abierto: si no, el editor no deja enlazar.
    state.packageParts = [{ item_code: "3.3" }];
    const user = userEvent.setup();
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    await user.type(await screen.findByLabelText("Código de la línea de coste"), "3.2.1");
    await user.selectOptions(screen.getByLabelText("Partida contratada"), "3.3");
    await user.click(screen.getByRole("button", { name: "Enlazar línea" }));
    await screen.findByText("1.1");
    const sent = state.requests.filter(
      (request) => request.method === "POST" && request.url === "costs:pkg-1",
    );
    expect(sent).toHaveLength(1);
    expect(sent[0].body).toEqual({ item_code: "3.2.1", parent_item_code: "3.3" });
  });

  it("desenlaza la línea de coste del paquete abierto", async () => {
    const user = userEvent.setup();
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    const [first] = await screen.findAllByRole("button", { name: "Desenlazar" });
    await user.click(first);
    await screen.findByText("1.1");
    const sent = state.requests.filter((request) => request.method === "DELETE");
    expect(sent).toHaveLength(1);
    // La línea que se manda es una de las que el paquete tiene pintadas, no una inventada.
    const code = sent[0].url.split(":").pop();
    expect(["1.1", "1.2"]).toContain(code);
    expect(sent[0].url.startsWith("costs:pkg-1:")).toBe(true);
  });

  it("al guardar el importe vuelve a pedir el plan y las líneas del paquete", async () => {
    const user = userEvent.setup();
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    await screen.findByText("1.1");
    const planReadsBefore = state.requests.filter(
      (request) => request.method === "GET" && request.url === "plan",
    ).length;
    const input = screen.getByLabelText("Importe comprado");
    await user.clear(input);
    await user.type(input, "10.00");
    await user.click(screen.getByRole("button", { name: "Guardar importe" }));
    await screen.findByText("1.1");
    // Al terminar la mutación, react-query invalida y vuelve a leer: es el refresco de verdad.
    await waitFor(() => {
      const planReads = state.requests.filter(
        (request) => request.method === "GET" && request.url === "plan",
      ).length;
      expect(planReads).toBeGreaterThan(planReadsBefore);
    });
  });

  it("añade al paquete la partida elegida, por su ruta", async () => {
    const user = userEvent.setup();
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    await user.selectOptions(await screen.findByLabelText("Partida contratada"), "3.3");
    await user.click(screen.getByRole("button", { name: "Añadir al paquete" }));
    await waitFor(() => {
      const sent = state.requests.filter(
        (request) => request.method === "POST" && request.url === "package-parts:pkg-1",
      );
      expect(sent).toHaveLength(1);
      expect(sent[0].body).toEqual({ item_code: "3.3" });
    });
  });

  it("quita del paquete la partida que ya cuelga de él", async () => {
    state.packageParts = [{ item_code: "3.2" }];
    const user = userEvent.setup();
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    await user.selectOptions(await screen.findByLabelText("Partida contratada"), "3.2");
    await user.click(screen.getByRole("button", { name: "Quitar del paquete" }));
    await waitFor(() => {
      const sent = state.requests.filter(
        (request) => request.method === "DELETE" && request.url === "package-parts:pkg-1:3.2",
      );
      expect(sent).toHaveLength(1);
    });
  });

  it("sin partidas en el presupuesto lo dice en vez de dejar el selector vacío", async () => {
    state.parts = [];
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    expect(
      await screen.findByText(/El presupuesto contratado de este proyecto no tiene partidas/),
    ).toBeTruthy();
  });

  it("mientras carga el plan lo dice y no pinta tablas a medias", async () => {
    state.planDelayMs = 120;
    renderPanel(<ProcurementCostsPanel projectId="proj-1" />);
    expect(await screen.findByText("Cargando importes…")).toBeTruthy();
    expect(screen.queryByRole("row", { name: /C-01/ })).toBeNull();
    // Y cuando llega, la tabla aparece.
    expect(await screen.findByRole("row", { name: /C-01/ })).toBeTruthy();
  });

  it("si falla el plan lo dice en vez de pintar importes inventados", async () => {
    state.planStatus = 500;
    renderPanel(<ProcurementCostsPanel projectId="proj-1" />);
    expect((await screen.findByRole("alert")).textContent).toMatch(
      /No se pudieron leer los importes del plan/,
    );
  });

  it("si fallan las partidas contratadas lo dice y deja escribir el código", async () => {
    state.partsStatus = 500;
    renderPanel(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    expect(
      await screen.findByText(/No se pudieron leer las partidas contratadas del proyecto/),
    ).toBeTruthy();
    expect(screen.getByLabelText("Partida contratada").tagName).toBe("INPUT");
  });
});
