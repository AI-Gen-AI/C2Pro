import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  PackageCostsEditor,
  ProcurementCostsTable,
  formatMoney,
  formatSignedMoney,
  type PackageCosts,
} from "./ProcurementPackageCosts";

const COSTS: PackageCosts = {
  currency: "EUR",
  contracted: "1000.00",
  forecast: "950.00",
  purchased: "900.00",
  variance_vs_forecast: "-50.00",
  margin_vs_contracted: "100.00",
  unbudgeted_cost: "50.00",
  lines: [
    { item_code: "3.2.1", parent_item_code: "3.2", amount: "800.00" },
    { item_code: "9.9", parent_item_code: null, amount: "50.00" },
  ],
};

const EMPTY: PackageCosts = {
  currency: "EUR",
  contracted: "1000.00",
  forecast: null,
  purchased: null,
  variance_vs_forecast: null,
  margin_vs_contracted: null,
  unbudgeted_cost: null,
};

/** Las partidas contratadas del proyecto, tal como las devuelve la ruta. */
const PARTS = [
  { item_code: "3.2", description: "Estructura", amount: "1000.00", currency: "EUR" },
  { item_code: "3.3", description: null, amount: "2500.00", currency: "EUR" },
];

describe("importes de compras", () => {
  it("enseña los cinco números con la moneda y el signo de las comparaciones", () => {
    render(<ProcurementCostsTable packages={[{ package_id: "p1", reference: "C-01", costs: COSTS }]} nodes={[]} />);
    const row = screen.getByRole("row", { name: /C-01/ });
    expect(within(row).getByText("1.000,00 EUR")).toBeInTheDocument();
    expect(within(row).getByText("950,00 EUR")).toBeInTheDocument();
    expect(within(row).getByText("900,00 EUR")).toBeInTheDocument();
    expect(within(row).getByText("-50,00 EUR")).toBeInTheDocument();
    expect(within(row).getByText("+100,00 EUR")).toBeInTheDocument();
  });

  it("el coste sin partida va como desglose dentro del previsto, no como sumando aparte", () => {
    render(<ProcurementCostsTable packages={[{ package_id: "p1", reference: "C-01", costs: COSTS }]} nodes={[]} />);
    const row = screen.getByRole("row", { name: /C-01/ });
    expect(within(row).getByText(/incluye 50,00 EUR sin partida contratada/)).toBeInTheDocument();
    expect(within(row).getAllByRole("cell")).toHaveLength(5);
  });

  it("lo que no se puede calcular se muestra como «sin dato», nunca como cero", () => {
    render(<ProcurementCostsTable packages={[]} nodes={[{ node_id: "n1", label: "3.2 Montaje", costs: EMPTY }]} />);
    const row = screen.getByRole("row", { name: /3.2 Montaje/ });
    expect(within(row).getAllByText("sin dato")).toHaveLength(4);
    const cells = within(row).getAllByRole("cell").map((cell) => cell.textContent ?? "");
    expect(cells.filter((text) => text.trim() === "0,00 EUR")).toHaveLength(0);
  });

  it("los nodos de la WBS se enseñan aparte de los paquetes y con su código", () => {
    render(
      <ProcurementCostsTable
        packages={[{ package_id: "p1", reference: "C-01", costs: COSTS }]}
        nodes={[{ node_id: "n1", label: "3.2 Montaje", costs: EMPTY }]}
      />,
    );
    expect(screen.getByRole("row", { name: /C-01/ })).toBeInTheDocument();
    expect(screen.getByRole("row", { name: /3.2 Montaje/ })).toBeInTheDocument();
  });

  it("formatea importes sin redondear la cadena decimal que manda la API", () => {
    expect(formatMoney("1000.00", "EUR")).toBe("1.000,00 EUR");
    expect(formatMoney("0.05", "EUR")).toBe("0,05 EUR");
    expect(formatMoney(null, "EUR")).toBe("sin dato");
    expect(formatSignedMoney("0.00", "EUR")).toBe("0,00 EUR");
    expect(formatSignedMoney(null, "EUR")).toBe("sin dato");
  });
});

describe("edición de los importes del paquete", () => {
  it("guarda el importe comprado con su moneda", async () => {
    const onSaveAmount = vi.fn();
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        onSaveAmount={onSaveAmount}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    const amount = screen.getByLabelText("Importe comprado");
    await userEvent.clear(amount);
    await userEvent.type(amount, "1250.50");
    await userEvent.click(screen.getByRole("button", { name: "Guardar importe" }));
    expect(onSaveAmount).toHaveBeenCalledWith("1250.50", "EUR");
  });

  it("sin moneda no deja guardar el importe y lo dice", () => {
    const onSaveAmount = vi.fn();
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={{ ...COSTS, currency: "" }}
        onSaveAmount={onSaveAmount}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: "Guardar importe" })).toBeDisabled();
    expect(screen.getByText(/Sin moneda no se guarda un importe/)).toBeInTheDocument();
    expect(onSaveAmount).not.toHaveBeenCalled();
  });

  it("deja vaciar el importe comprado para volver a «sin dato»", async () => {
    const onSaveAmount = vi.fn();
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        onSaveAmount={onSaveAmount}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    await userEvent.clear(screen.getByLabelText("Importe comprado"));
    await userEvent.click(screen.getByRole("button", { name: "Guardar importe" }));
    expect(onSaveAmount).toHaveBeenCalledWith(null, "EUR");
  });

  it("enlaza una línea de coste a la partida elegida en el selector", async () => {
    const onLinkCostLine = vi.fn();
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        contractedParts={PARTS}
        onSaveAmount={vi.fn()}
        onLinkCostLine={onLinkCostLine}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    await userEvent.type(screen.getByLabelText("Código de la línea de coste"), "3.2.2");
    await userEvent.selectOptions(screen.getByLabelText("Partida contratada"), "3.2");
    await userEvent.click(screen.getByRole("button", { name: "Enlazar línea" }));
    expect(onLinkCostLine).toHaveBeenCalledWith("3.2.2", "3.2");
  });

  it("no deja enlazar la línea a una partida que no cuelga del paquete", async () => {
    const onLinkCostLine = vi.fn();
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        contractedParts={PARTS}
        packageContractedParts={["3.3"]}
        onSaveAmount={vi.fn()}
        onLinkCostLine={onLinkCostLine}
        onUnlinkCostLine={vi.fn()}
        onLinkContractedPart={vi.fn()}
        onUnlinkContractedPart={vi.fn()}
      />,
    );
    await userEvent.type(screen.getByLabelText("Código de la línea de coste"), "3.2.2");
    await userEvent.selectOptions(screen.getByLabelText("Partida contratada"), "3.2");

    expect(screen.getByRole("button", { name: "Enlazar línea" })).toBeDisabled();
    expect(
      screen.getByText(/esa partida no está enlazada a este paquete/i),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Enlazar línea" }));
    expect(onLinkCostLine).not.toHaveBeenCalled();
  });

  it("el selector enseña el código, el nombre y el importe de cada partida contratada", () => {
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        contractedParts={PARTS}
        onSaveAmount={vi.fn()}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    const select = screen.getByLabelText("Partida contratada");
    expect(select.tagName).toBe("SELECT");
    const options = within(select).getAllByRole("option").map((option) => option.textContent);
    expect(options).toEqual([
      "Sin partida contratada",
      "3.2 · Estructura · 1.000,00 EUR",
      "3.3 · 2.500,00 EUR",
    ]);
  });

  it("mientras no llegan las partidas el selector está apagado y lo dice", () => {
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        contractedParts={null}
        onSaveAmount={vi.fn()}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    const select = screen.getByLabelText("Partida contratada");
    expect(select).toBeDisabled();
    expect(within(select).getByRole("option")).toHaveTextContent("Cargando partidas…");
  });

  it("si falla la lectura de partidas lo dice y deja escribir el código", async () => {
    const onLinkCostLine = vi.fn();
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        contractedParts={null}
        contractedPartsError
        onSaveAmount={vi.fn()}
        onLinkCostLine={onLinkCostLine}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "No se pudieron leer las partidas contratadas del proyecto",
    );
    const field = screen.getByLabelText("Partida contratada");
    expect(field.tagName).toBe("INPUT");
    await userEvent.type(screen.getByLabelText("Código de la línea de coste"), "3.2.2");
    await userEvent.type(field, "3.2");
    await userEvent.click(screen.getByRole("button", { name: "Enlazar línea" }));
    expect(onLinkCostLine).toHaveBeenCalledWith("3.2.2", "3.2");
  });

  it("si el proyecto no tiene partidas contratadas lo dice, no pinta un selector vacío", () => {
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        contractedParts={[]}
        onSaveAmount={vi.fn()}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    expect(screen.getByText(/no tiene partidas: la línea se guarda sin partida/)).toBeInTheDocument();
    const options = within(screen.getByLabelText("Partida contratada")).getAllByRole("option");
    expect(options.map((option) => option.textContent)).toEqual(["Sin partida contratada"]);
  });

  it("permite enlazar una línea sin partida contratada", async () => {
    const onLinkCostLine = vi.fn();
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        contractedParts={PARTS}
        onSaveAmount={vi.fn()}
        onLinkCostLine={onLinkCostLine}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    await userEvent.type(screen.getByLabelText("Código de la línea de coste"), "9.9.1");
    await userEvent.click(screen.getByRole("button", { name: "Enlazar línea" }));
    expect(onLinkCostLine).toHaveBeenCalledWith("9.9.1", null);
  });

  it("desenlaza la línea elegida y dice cuál es su partida", async () => {
    const onUnlinkCostLine = vi.fn();
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        onSaveAmount={vi.fn()}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={onUnlinkCostLine}
      />,
    );
    const rows = screen.getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("3.2.1");
    expect(rows[0]).toHaveTextContent("3.2");
    expect(rows[1]).toHaveTextContent("sin partida contratada");
    await userEvent.click(screen.getAllByRole("button", { name: "Desenlazar" })[1]);
    expect(onUnlinkCostLine).toHaveBeenCalledWith("9.9");
  });

  it("avisa cuando el guardado falla y bloquea mientras está pendiente", () => {
    const { rerender } = render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        failed
        onSaveAmount={vi.fn()}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("No se pudo guardar");
    rerender(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        pending
        onSaveAmount={vi.fn()}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: "Guardar importe" })).toBeDisabled();
  });

  it("no enseña el identificador del paquete, solo su referencia", () => {
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={COSTS}
        onSaveAmount={vi.fn()}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    expect(screen.queryByText(/[0-9a-f]{8}-[0-9a-f]{4}/)).toBeNull();
  });
});

describe("moneda de cada línea de coste", () => {
  it("pinta cada línea con su moneda, no con la del paquete", () => {
    const mixed: PackageCosts = {
      ...COSTS,
      currency: "EUR",
      lines: [
        { item_code: "3.2.1", parent_item_code: "3.2", amount: "800.00", currency: "EUR" },
        { item_code: "3.2.2", parent_item_code: "3.2", amount: "70.00", currency: "USD" },
      ],
    };
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={mixed}
        onSaveAmount={vi.fn()}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    expect(screen.getByText(/800,00 EUR/)).toBeInTheDocument();
    expect(screen.getByText(/70,00 USD/)).toBeInTheDocument();
    expect(screen.queryByText(/70,00 EUR/)).toBeNull();
  });

  it("una línea sin moneda sale como «sin dato», nunca con la del paquete", () => {
    const withoutCurrency: PackageCosts = {
      ...COSTS,
      currency: "EUR",
      lines: [{ item_code: "3.2.3", parent_item_code: null, amount: "42.00", currency: null }],
    };
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={withoutCurrency}
        onSaveAmount={vi.fn()}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
      />,
    );
    expect(screen.queryByText(/42,00/)).toBeNull();
    expect(screen.getByText(/sin partida contratada · sin dato/)).toBeInTheDocument();
  });
});

describe("partida contratada del paquete", () => {
  const part = { item_code: "3.2", description: "Estructura", amount: "1000.00", currency: "EUR" };

  it("ofrece añadir al paquete la partida que aún no cuelga de él", async () => {
    const onLink = vi.fn();
    const onUnlink = vi.fn();
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={EMPTY}
        onSaveAmount={vi.fn()}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
        contractedParts={[part]}
        packageContractedParts={[]}
        onLinkContractedPart={onLink}
        onUnlinkContractedPart={onUnlink}
      />,
    );

    await userEvent.selectOptions(screen.getByLabelText("Partida contratada"), "3.2");
    await userEvent.click(screen.getByRole("button", { name: "Añadir al paquete" }));

    expect(onLink).toHaveBeenCalledWith("3.2");
    expect(onUnlink).not.toHaveBeenCalled();
  });

  it("cuando la partida ya cuelga del paquete, ofrece quitarla", async () => {
    const onLink = vi.fn();
    const onUnlink = vi.fn();
    render(
      <PackageCostsEditor
        reference="C-01"
        costs={EMPTY}
        onSaveAmount={vi.fn()}
        onLinkCostLine={vi.fn()}
        onUnlinkCostLine={vi.fn()}
        contractedParts={[part]}
        packageContractedParts={["3.2"]}
        onLinkContractedPart={onLink}
        onUnlinkContractedPart={onUnlink}
      />,
    );

    await userEvent.selectOptions(screen.getByLabelText("Partida contratada"), "3.2");
    await userEvent.click(screen.getByRole("button", { name: "Quitar del paquete" }));

    expect(onUnlink).toHaveBeenCalledWith("3.2");
    expect(onLink).not.toHaveBeenCalled();
  });
});

