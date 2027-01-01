import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { ProcurementPlanView } from "@/lib/api/generated/models";
import {
  ProcurementCalendar,
  calendarBuckets,
  unconfirmedDeadlines,
} from "./ProcurementCalendar";

function packageView(id: string, reference: string, name: string) {
  return {
    id,
    reference,
    name,
    wbs: { node_id: "node-1", code: "1.2", name: "Montaje", baseline_id: "base-1", baseline_no: 1 },
    incoterm: null,
    components: [],
    wbs_history: [],
    current_status: null,
    status_history: [],
    critical: false,
  };
}

function plan(): ProcurementPlanView {
  return {
    project_id: "project-1",
    as_of: "2027-02-10",
    packages: [
      packageView("p-5", "PKG-005", "Bombas"),
      packageView("p-45", "PKG-045", "Cuadro eléctrico"),
      packageView("p-bought", "PKG-060", "Válvulas"),
      packageView("p-late", "PKG-010", "Cableado"),
      packageView("p-open", "PKG-070", "Soportes"),
    ],
    deadlines: [
      { package_id: "p-5", buy_by: "2027-02-15", is_estimate: false, days_remaining: 5, band: "tight", purchased: false, missing_reason: null },
      { package_id: "p-45", buy_by: "2027-03-27", is_estimate: false, days_remaining: 45, band: "on_time", purchased: false, missing_reason: null },
      { package_id: "p-bought", buy_by: "2027-02-12", is_estimate: false, days_remaining: 2, band: "tight", purchased: true, missing_reason: null },
      { package_id: "p-late", buy_by: "2027-02-01", is_estimate: false, days_remaining: -9, band: "late", purchased: false, missing_reason: null },
      { package_id: "p-open", buy_by: null, is_estimate: false, days_remaining: null, band: null, purchased: false, missing_reason: "timing_not_confirmed" },
    ],
    coverage: [],
  };
}

describe("ProcurementCalendar", () => {
  it("builds cumulative windows from the projection, without overdue or purchased rows", () => {
    const buckets = calendarBuckets(plan());

    expect(buckets[30].map((entry) => entry.package.id)).toEqual(["p-5"]);
    expect(buckets[60].map((entry) => entry.package.id)).toEqual(["p-5", "p-45"]);
    expect(buckets[90].map((entry) => entry.package.id)).toEqual(["p-5", "p-45"]);
  });

  it("marks a limit that is only an estimate, so it does not pass for a confirmed one", () => {
    const estimated = plan();
    estimated.deadlines = estimated.deadlines.map((deadline) =>
      deadline.package_id === "p-5" ? { ...deadline, is_estimate: true } : deadline,
    );

    render(<ProcurementCalendar plan={estimated} />);

    expect(screen.getByText("Estimado")).toBeTruthy();
  });

  it("counts packages whose limit is not confirmed", () => {
    expect(unconfirmedDeadlines(plan())).toBe(1);
  });

  it("shows the 30 day window first and switches to 60", async () => {
    const user = userEvent.setup();
    render(<ProcurementCalendar plan={plan()} />);

    expect(screen.getByText("PKG-005")).toBeTruthy();
    expect(screen.queryByText("PKG-045")).toBeNull();
    expect(screen.getByText(/1 paquete sin plazo confirmado/)).toBeTruthy();

    await user.click(screen.getByRole("tab", { name: "60 días" }));

    expect(screen.getByText("PKG-005")).toBeTruthy();
    expect(screen.getByText("PKG-045")).toBeTruthy();
    expect(screen.queryByText("PKG-060")).toBeNull();
    expect(screen.queryByText("PKG-010")).toBeNull();
  });

  it("says there is nothing to buy when the window is empty", async () => {
    const user = userEvent.setup();
    const empty = plan();
    empty.deadlines = empty.deadlines.map((deadline) => ({ ...deadline, purchased: true }));
    render(<ProcurementCalendar plan={empty} />);

    expect(screen.getByRole("status").textContent).toContain("Nada que comprar en los próximos 30 días");
    await user.click(screen.getByRole("tab", { name: "90 días" }));
    expect(screen.getByRole("status").textContent).toContain("Nada que comprar en los próximos 90 días");
  });
});
