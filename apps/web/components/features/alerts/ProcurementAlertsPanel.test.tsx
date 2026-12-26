import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  ProcurementAlertsPanel,
  type ProcurementAlertRow,
} from "./ProcurementAlertsPanel";

const launch: ProcurementAlertRow = {
  id: "a2b35956-96c2-4f88-af2e-4ff5d98a7d20",
  packageName: "Bombas de proceso",
  milestone: "buy_before",
  dueDate: "2027-04-10",
  activityName: "Montaje de bombas",
  band: "tight",
  severity: "high",
};

describe("Alertas de compras", () => {
  it("shows each milestone's date, not an internal ID or a substituted arrival date", () => {
    render(
      <ProcurementAlertsPanel
        state={{
          kind: "ready",
          hasUnverifiedPackages: false,
          alerts: [
            launch,
            {
              ...launch,
              id: "arrival",
              milestone: "arrival",
              dueDate: "2027-05-08",
              band: "on_time",
              severity: "medium",
              arrivalConflict: {
                date: "2027-05-17",
                origin: "supplier_confirmed",
              },
            },
          ],
        }}
      />,
    );
    const [buy, arrival] = screen.getAllByRole("article", {
      name: "Bombas de proceso",
    });
    expect(within(buy).getByText("Comprar antes de")).toBeInTheDocument();
    expect(within(buy).getByText("10/04/2027")).toBeInTheDocument();
    expect(within(buy).getByText("Justo")).toBeInTheDocument();
    expect(within(buy).queryByText("08/05/2027")).not.toBeInTheDocument();
    expect(
      within(arrival).getByText("Fecha necesaria en obra"),
    ).toBeInTheDocument();
    expect(within(arrival).getByText("08/05/2027")).toBeInTheDocument();
    expect(within(arrival).getByText("17/05/2027")).toBeInTheDocument();
    expect(
      within(arrival).getByText("Llegada confirmada por el proveedor"),
    ).toBeInTheDocument();
    expect(within(arrival).getByText("En riesgo")).toBeInTheDocument();
    expect(screen.queryByText(launch.id)).not.toBeInTheDocument();
  });

  it("puts the more urgent alert first without altering the plan's dates", () => {
    render(
      <ProcurementAlertsPanel
        state={{
          kind: "ready",
          hasUnverifiedPackages: false,
          alerts: [
            launch,
            {
              ...launch,
              id: "late",
              packageName: "Cuadros eléctricos",
              band: "late",
              severity: "critical",
            },
          ],
        }}
      />,
    );
    const cards = screen.getAllByRole("article");
    expect(cards[0]).toHaveAccessibleName("Cuadros eléctricos");
    expect(cards[1]).toHaveAccessibleName("Bombas de proceso");
  });

  it("does not confuse a verified empty result with an information gap", () => {
    const { rerender } = render(
      <ProcurementAlertsPanel
        state={{ kind: "ready", alerts: [], hasUnverifiedPackages: true }}
      />,
    );
    expect(
      screen.getByText(/Hay paquetes sin fechas o plazos verificados/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Sin avisos para los plazos/)).toBeInTheDocument();
    expect(
      screen.queryByText("No hay alertas de compras activas."),
    ).not.toBeInTheDocument();
    rerender(
      <ProcurementAlertsPanel
        state={{ kind: "ready", alerts: [], hasUnverifiedPackages: false }}
      />,
    );
    expect(
      screen.getByText("No hay alertas de compras activas."),
    ).toBeInTheDocument();
  });

  it("labels invalid dates safely and separates planned arrival from receiving goods", () => {
    render(
      <ProcurementAlertsPanel
        state={{
          kind: "ready",
          hasUnverifiedPackages: true,
          alerts: [
            {
              ...launch,
              milestone: "arrival",
              band: "late",
              severity: "critical",
              dueDate: "2027-02-30",
              arrivalConflict: { date: "2027-04-11", origin: "forecast" },
            },
          ],
        }}
      />,
    );
    expect(screen.getByText("Tarde")).toBeInTheDocument();
    expect(screen.getByText("Fecha no disponible")).toBeInTheDocument();
    expect(screen.getByText("Llegada prevista")).toBeInTheDocument();
    expect(
      screen.getByText("Esta fecha no confirma la recepción en obra."),
    ).toBeInTheDocument();
  });

  it("does not claim there are no alerts while fetching or after an error, and can retry", () => {
    const retry = vi.fn();
    const { rerender } = render(
      <ProcurementAlertsPanel state={{ kind: "loading" }} />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Comprobando");
    expect(
      screen.queryByText("No hay alertas de compras activas."),
    ).not.toBeInTheDocument();
    rerender(<ProcurementAlertsPanel state={{ kind: "error", retry }} />);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "No se pudieron cargar",
    );
    fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(retry).toHaveBeenCalledTimes(1);
  });
});
