import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ProcurementPlanView } from "@/lib/api/generated/models";
import {
  ProcurementMilestoneAlerts,
  milestoneAlerts,
  type MilestoneAlert,
} from "./ProcurementMilestoneAlerts";

function alert(overrides: Partial<MilestoneAlert> = {}): MilestoneAlert {
  return {
    package_id: "p-1",
    package_reference: "PKG-001",
    package_name: "Bombas",
    kind: "purchase_limit",
    title: "Comprar antes de",
    due_date: "2027-02-18",
    is_estimate: false,
    severity: "high",
    band: "fair",
    missing_reason: null,
    ...overrides,
  };
}

function plan(alerts?: unknown): ProcurementPlanView {
  const view = {
    project_id: "project-1",
    as_of: "2027-02-10",
    packages: [],
    deadlines: [],
    coverage: [],
  } as ProcurementPlanView;
  if (alerts !== undefined) {
    Object.assign(view, { milestone_alerts: alerts });
  }
  return view;
}

describe("milestoneAlerts", () => {
  it("returns nothing when the response does not carry the field", () => {
    expect(milestoneAlerts(plan())).toEqual([]);
  });

  it("orders by severity and then by the closest date", () => {
    const read = milestoneAlerts(
      plan([
        alert({ package_id: "p-medium", package_reference: "PKG-D", due_date: null, severity: "medium", band: "no_evidence" }),
        alert({ package_id: "p-high", package_reference: "PKG-C", due_date: "2027-02-25", severity: "high" }),
        alert({ package_id: "p-late", package_reference: "PKG-A", due_date: "2027-02-01", severity: "critical", band: "late" }),
        alert({ package_id: "p-tight", package_reference: "PKG-B", due_date: "2027-02-12", severity: "high" }),
      ]),
    );

    expect(read.map((item) => item.package_reference)).toEqual([
      "PKG-A",
      "PKG-B",
      "PKG-C",
      "PKG-D",
    ]);
  });

  it("ignores entries whose shape is not an alert", () => {
    const read = milestoneAlerts(
      plan([
        alert(),
        { package_id: "p-2", severity: "urgent" },
        { package_id: "p-3", package_reference: "PKG-003", package_name: "Válvulas", title: "Comprar antes de", due_date: null, severity: "high", band: "desconocida" },
        "no soy una alerta",
        null,
      ]),
    );

    expect(read).toHaveLength(1);
    expect(read[0].package_reference).toBe("PKG-001");
  });
});

describe("ProcurementMilestoneAlerts", () => {
  it("says there are no alerts when the plan carries none", () => {
    render(<ProcurementMilestoneAlerts plan={plan([])} />);

    expect(screen.getByRole("status").textContent).toContain("Sin alertas de compras");
  });

  it("shows severity, package, milestone and date of each alert", () => {
    render(
      <ProcurementMilestoneAlerts
        plan={plan([
          alert({ package_id: "p-late", package_reference: "PKG-010", package_name: "Cableado", severity: "critical", band: "late", due_date: "2027-02-01" }),
        ])}
      />,
    );

    const list = screen.getByRole("list", { name: "Alertas de compras" });
    const row = within(list).getAllByRole("listitem")[0];
    expect(within(row).getByText("Crítica")).toBeTruthy();
    expect(within(row).getByText("PKG-010 · Cableado")).toBeTruthy();
    expect(within(row).getByText("Comprar antes de")).toBeTruthy();
    expect(within(row).getByText("1 feb 2027")).toBeTruthy();
    expect(row.textContent).toContain("Tarde");
    expect(row.textContent).toContain("El límite ya pasó y el paquete no consta comprado.");
  });

  it("names the datum that is missing instead of showing a date", () => {
    render(
      <ProcurementMilestoneAlerts
        plan={plan([
          alert({
            package_id: "p-open",
            package_reference: "PKG-070",
            package_name: "Soportes",
            due_date: null,
            severity: "medium",
            band: "no_evidence",
            missing_reason: "sin fecha límite confirmada del paquete",
          }),
        ])}
      />,
    );

    const list = screen.getByRole("list", { name: "Alertas de compras" });
    const row = within(list).getAllByRole("listitem")[0];
    expect(row.querySelector("time")).toBeNull();
    expect(row.textContent).toContain(
      "No se puede calcular: sin fecha límite confirmada del paquete.",
    );
  });
});

describe("ProcurementMilestoneAlerts · estimado", () => {
  it("marca como estimado el límite que no está confirmado", () => {
    render(
      <ProcurementMilestoneAlerts
        plan={plan([alert({ package_id: "p-est", is_estimate: true })])}
      />,
    );

    const item = screen.getByRole("listitem");
    expect(within(item).getByText("estimado")).toBeInTheDocument();
  });

  it("no marca nada cuando el límite está confirmado", () => {
    render(
      <ProcurementMilestoneAlerts
        plan={plan([alert({ package_id: "p-conf", is_estimate: false })])}
      />,
    );

    expect(screen.queryByText("estimado")).toBeNull();
  });

  it("una alerta sin el campo se ignora en lugar de mostrarse sin marca", () => {
    const { is_estimate: _omit, ...withoutFlag } = alert();
    render(<ProcurementMilestoneAlerts plan={plan([withoutFlag])} />);

    expect(screen.getByText("Sin alertas de compras.")).toBeInTheDocument();
  });
});
