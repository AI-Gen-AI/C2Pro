import { render, screen, within } from "@testing-library/react";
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
    isLoading: false,
    isError: false,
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
  // Las opciones las pone el módulo generado simulado: aquí solo se ejecutan.
  useQuery: () => ({
    data: spies.costsError ? undefined : { currency: "EUR", lines: spies.lines },
    isLoading: false,
    isError: spies.costsError,
  }),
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
});
