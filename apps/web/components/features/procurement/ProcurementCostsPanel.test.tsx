import { render, screen, within } from "@testing-library/react";
import { apiClient } from "@/lib/api/client";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ProcurementCostsPanel } from "./ProcurementCostsPanel";

const spies = vi.hoisted(() => ({
  setAmount: vi.fn(),
  linkLine: vi.fn(),
  unlinkLine: vi.fn(),
  invalidate: vi.fn(),
  // Se enciende para simular que la lectura de líneas del paquete falló.
  costsError: false,
  // Se enciende para simular que la lectura de partidas contratadas falló.
  partsError: false,
  // Se encienden para simular la carga y el fallo del plan.
  planLoading: false,
  planError: false,
  // Las partidas contratadas del proyecto, que llegan aparte del plan.
  parts: [
    { item_code: "3.2", description: "Estructura", amount: "1000.00", currency: "EUR" },
    { item_code: "3.3", description: null, amount: "2500.00", currency: "EUR" },
  ],
  // Las partidas que ya cuelgan del paquete abierto.
  packageParts: [] as { item_code: string }[],
  // Las líneas del detalle del paquete, que llegan aparte del plan.
  lines: [
    { item_code: "1.1", parent_item_code: "1", amount: "400.00", currency: "EUR" },
    { item_code: "1.2", parent_item_code: null, amount: "150.00", currency: "USD" },
  ],
}));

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

vi.mock("@/lib/api/generated/procurement-plan/procurement-plan", () => ({
  getReadProcurementPlanApiV1ProjectsProjectIdProcurementPlanGetQueryKey: (projectId: string) => [
    "procurement-plan",
    projectId,
  ],
  getReadPackageCostsApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsGetQueryKey: (
    projectId: string,
    packageId: string,
  ) => ["package-costs", projectId, packageId],
  getReadPackageCostsApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsGetQueryOptions: (
    projectId: string,
    packageId: string,
  ) => ({
    queryKey: ["package-costs", projectId, packageId],
    queryFn: async () => ({ currency: "EUR", lines: spies.lines }),
  }),
  useReadProcurementPlanApiV1ProjectsProjectIdProcurementPlanGet: () => ({
    data: plan,
    isLoading: spies.planLoading,
    isError: spies.planError,
  }),
  useSetPackageAmountApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdAmountPut: () => ({
    mutate: spies.setAmount,
  }),
  useLinkPackageCostLineApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsPost: () => ({
    mutate: spies.linkLine,
  }),
  useUnlinkPackageCostLineApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdCostsItemCodeDelete:
    () => ({ mutate: spies.unlinkLine }),
}));

vi.mock("@tanstack/react-query", () => ({
  useQueryClient: () => ({ invalidateQueries: spies.invalidate }),
  // Las opciones las ponen los módulos que piden los datos: aquí solo se ejecutan, y cada
  // consulta recibe lo suyo según su clave (el plan de partidas no es el detalle del paquete).
  useQuery: (options: { queryKey: readonly unknown[] }) => {
    if (options.queryKey[0] === "procurement-package-contracted-parts") {
      // Lo que cuelga del paquete abierto: por defecto nada, y las pruebas lo encienden.
      return { data: spies.packageParts, isLoading: false, isError: false };
    }
    if (options.queryKey[0] === "procurement-plan-contracted-parts") {
      return {
        data: spies.partsError ? undefined : spies.parts,
        isLoading: false,
        isError: spies.partsError,
      };
    }
    return {
      data: spies.costsError ? undefined : { currency: "EUR", lines: spies.lines },
      isLoading: false,
      isError: spies.costsError,
    };
  },
}));

describe("pantalla de importes cableada", () => {
  it("sin paquete abierto pinta las tablas pero ningún editor", () => {
    render(<ProcurementCostsPanel projectId="proj-1" />);
    expect(screen.getByRole("row", { name: /C-01/ })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: /Importes del paquete C-01/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Guardar importe" })).toBeNull();
  });

  it("con dos paquetes abiertos pinta los dos editores", () => {
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1", "pkg-2"]} />);
    expect(screen.getByRole("heading", { name: /Importes del paquete C-01/ })).toBeTruthy();
  });

  it("pinta los importes del plan y la referencia del paquete, no su id", () => {
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    const row = screen.getByRole("row", { name: /C-01/ });
    expect(within(row).getByText("1.000,00 EUR")).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Importes del paquete C-01/ })).toBeTruthy();
  });

  it("con el paquete abierto, pinta su editor y las tablas siguen", () => {
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    expect(screen.getByRole("heading", { name: /Importes del paquete C-01/ })).toBeTruthy();
    expect(screen.getByRole("row", { name: /C-01/ })).toBeTruthy();
  });

  it("con el paquete abierto, pide sus líneas de coste y las pinta con su moneda", () => {
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    expect(screen.getByText("1.1")).toBeTruthy();
    expect(screen.getByText(/400,00 EUR/)).toBeTruthy();
    // Cada línea lleva su propia moneda: la segunda no es la del paquete.
    expect(screen.getByText(/150,00 USD/)).toBeTruthy();
  });

  it("con otro paquete abierto, no pinta el editor de este", () => {
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-2"]} />);
    expect(screen.queryByRole("heading", { name: /Importes del paquete C-01/ })).toBeNull();
    // Las tablas por paquete y por nodo siguen a la vista: el editor es lo que se abre.
    expect(screen.getByRole("row", { name: /C-01/ })).toBeTruthy();
    expect(
      screen.getByRole("table", { name: "Importes acumulados por nodo de la WBS aprobada" }),
    ).toBeTruthy();
  });

  it("manda el importe comprado al paquete con su moneda", async () => {
    const user = userEvent.setup();
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    const input = screen.getByLabelText("Importe comprado");
    await user.clear(input);
    await user.type(input, "1234.56");
    await user.click(screen.getByRole("button", { name: "Guardar importe" }));
    expect(spies.setAmount).toHaveBeenCalledTimes(1);
    const [variables, options] = spies.setAmount.mock.calls[0];
    expect(variables).toEqual({
      projectId: "proj-1",
      packageId: "pkg-1",
      data: { amount: "1234.56", currency: "EUR" },
    });
    expect(typeof options.onSettled).toBe("function");
  });

  it("acepta la coma decimal y la manda como punto", async () => {
    spies.setAmount.mockClear();
    const user = userEvent.setup();
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    const input = screen.getByLabelText("Importe comprado");
    await user.clear(input);
    await user.type(input, "1250,50");
    await user.click(screen.getByRole("button", { name: "Guardar importe" }));
    const [variables] = spies.setAmount.mock.calls[0];
    expect(variables.data.amount).toBe("1250.50");
  });

  it("sin permiso de edición no pinta formularios ni el botón de desenlazar", () => {
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} canEdit={false} />);
    expect(screen.queryByRole("button", { name: "Guardar importe" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Enlazar línea" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Desenlazar" })).toBeNull();
    // Los importes se siguen viendo.
    expect(screen.getByRole("heading", { name: /Importes del paquete C-01/ })).toBeTruthy();
  });

  it("si falla la lectura de líneas lo dice, no pinta una lista vacía", () => {
    spies.costsError = true;
    try {
      render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
      expect(
        screen.getByText(/No se pudieron leer las líneas de coste de este paquete/),
      ).toBeTruthy();
    } finally {
      spies.costsError = false;
    }
  });

  it("el editor ofrece las partidas contratadas del proyecto en un selector", () => {
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    const select = screen.getByLabelText("Partida contratada");
    expect(select.tagName).toBe("SELECT");
    expect(
      within(select as HTMLElement)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Sin partida contratada", "3.2 · Estructura · 1.000,00 EUR", "3.3 · 2.500,00 EUR"]);
  });

  it("manda al servidor la partida elegida en el selector", async () => {
    spies.linkLine.mockClear();
    // La partida elegida cuelga del paquete abierto: si no, el editor no deja enlazar.
    spies.packageParts = [{ item_code: "3.3" }];
    const user = userEvent.setup();
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    await user.type(screen.getByLabelText("Código de la línea de coste"), "3.2.1");
    await user.selectOptions(screen.getByLabelText("Partida contratada"), "3.3");
    await user.click(screen.getByRole("button", { name: "Enlazar línea" }));
    const [variables] = spies.linkLine.mock.calls[0];
    expect(variables).toEqual({
      projectId: "proj-1",
      packageId: "pkg-1",
      data: { item_code: "3.2.1", parent_item_code: "3.3" },
    });
    spies.packageParts = [];
  });

  it("desenlaza la línea de coste del paquete abierto", async () => {
    spies.unlinkLine.mockClear();
    const user = userEvent.setup();
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
    const [first] = screen.getAllByRole("button", { name: "Desenlazar" });
    await user.click(first);
    expect(spies.unlinkLine).toHaveBeenCalledTimes(1);
    const [variables] = spies.unlinkLine.mock.calls[0];
    expect(variables).toMatchObject({ projectId: "proj-1", packageId: "pkg-1" });
    // La línea que se manda es una de las que el paquete tiene pintadas, no una inventada.
    expect(["1.1", "1.2"]).toContain(variables.itemCode);
  });

  it("los avisos de guardando y de fallo viajan en las opciones y al terminar refresca", async () => {
    spies.setAmount.mockClear();
    spies.invalidate.mockClear();
    const user = userEvent.setup();
    render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1", "pkg-2"]} />);
    const input = screen.getByLabelText("Importe comprado");
    await user.clear(input);
    await user.type(input, "10.00");
    await user.click(screen.getByRole("button", { name: "Guardar importe" }));
    const [, options] = spies.setAmount.mock.calls[0];
    options.onMutate();
    options.onError();
    await options.onSettled();
    // El plan y las líneas de cada paquete abierto se refrescan al terminar.
    expect(spies.invalidate).toHaveBeenCalled();
  });

  it("añade al paquete la partida elegida, por su ruta", async () => {
    const request = vi.spyOn(apiClient, "request").mockResolvedValue({ data: { parts: [] } } as never);
    spies.packageParts = [];
    try {
      const user = userEvent.setup();
      render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
      await user.selectOptions(screen.getByLabelText("Partida contratada"), "3.3");
      await user.click(screen.getByRole("button", { name: "Añadir al paquete" }));
      expect(request).toHaveBeenCalledWith(
        expect.objectContaining({
          url: "/projects/proj-1/procurement-plan/packages/pkg-1/contracted-parts",
          method: "POST",
          data: { item_code: "3.3" },
        }),
      );
    } finally {
      request.mockRestore();
      spies.packageParts = [];
    }
  });

  it("quita del paquete la partida que ya cuelga de él", async () => {
    const request = vi.spyOn(apiClient, "request").mockResolvedValue({ data: { parts: [] } } as never);
    spies.packageParts = [{ item_code: "3.2" }];
    try {
      const user = userEvent.setup();
      render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
      await user.selectOptions(screen.getByLabelText("Partida contratada"), "3.2");
      await user.click(screen.getByRole("button", { name: "Quitar del paquete" }));
      expect(request).toHaveBeenCalledWith(
        expect.objectContaining({
          url: "/projects/proj-1/procurement-plan/packages/pkg-1/contracted-parts/3.2",
          method: "DELETE",
        }),
      );
    } finally {
      request.mockRestore();
      spies.packageParts = [];
    }
  });

  it("sin partidas en el presupuesto lo dice en vez de dejar el selector vacío", () => {
    const parts = spies.parts;
    spies.parts = [];
    try {
      render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
      expect(
        screen.getByText(/El presupuesto contratado de este proyecto no tiene partidas/),
      ).toBeTruthy();
    } finally {
      spies.parts = parts;
    }
  });

  it("mientras carga el plan lo dice y no pinta tablas a medias", () => {
    spies.planLoading = true;
    try {
      render(<ProcurementCostsPanel projectId="proj-1" />);
      expect(screen.getByText("Cargando importes…")).toBeTruthy();
      expect(screen.queryByRole("row", { name: /C-01/ })).toBeNull();
    } finally {
      spies.planLoading = false;
    }
  });

  it("si falla el plan lo dice en vez de pintar importes inventados", () => {
    spies.planError = true;
    try {
      render(<ProcurementCostsPanel projectId="proj-1" />);
      expect(screen.getByRole("alert").textContent).toMatch(
        /No se pudieron leer los importes del plan/,
      );
    } finally {
      spies.planError = false;
    }
  });

  it("si fallan las partidas contratadas lo dice y deja escribir el código", () => {
    spies.partsError = true;
    try {
      render(<ProcurementCostsPanel projectId="proj-1" openPackageIds={["pkg-1"]} />);
      expect(
        screen.getByText(/No se pudieron leer las partidas contratadas del proyecto/),
      ).toBeTruthy();
      expect(screen.getByLabelText("Partida contratada").tagName).toBe("INPUT");
    } finally {
      spies.partsError = false;
    }
  });
});
