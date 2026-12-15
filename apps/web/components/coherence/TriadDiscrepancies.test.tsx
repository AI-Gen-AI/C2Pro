import { describe, expect, it } from "vitest";
import { render, screen, within } from "@/src/tests/test-utils";
import type { AlertResponse } from "@/lib/api/generated/models";
import {
  NO_DISCREPANCIES_MESSAGE,
  TriadDiscrepancies,
} from "./TriadDiscrepancies";

function alert(
  extra: Partial<AlertResponse> & { rule_code: string },
): AlertResponse {
  return {
    id: extra.rule_code,
    project_id: "p1",
    tenant_id: "t1",
    category: "BUDGET",
    severity: "high",
    message: "English message",
    status: "open",
    created_at: "2026-12-15T10:00:00Z",
    ...extra,
  } as AlertResponse;
}

const amount = alert({
  rule_code: "DET-CRS-NEGMARGIN",
  coherence_facts: {
    kind: "AMOUNT",
    contract_total: 14_800_000,
    budget_total: 15_350_000,
    currency: "EUR",
  },
});
const deadline = alert({
  rule_code: "ADV-SCHDEAD-PROVISIONAL",
  severity: "medium",
  coherence_facts: {
    kind: "DEADLINE",
    contract_deadline: "2027-12-26",
    schedule_end: "2028-02-04",
    days_late: 40,
  },
});
const reviewFinding = alert({
  rule_code: "AI_EXTRACTED",
  message: "Penalty clause is vague",
});

describe("TriadDiscrepancies", () => {
  it("lists only cross-document discrepancies with the requested columns", () => {
    render(
      <TriadDiscrepancies
        projectId="p1"
        alerts={[amount, deadline, reviewFinding]}
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Discrepancias entre documentos" }),
    ).toBeInTheDocument();
    for (const column of [
      "Tipo",
      "Qué dice el contrato",
      "Qué dice el presupuesto o el cronograma",
      "Diferencia",
      "Gravedad",
      "Estado",
    ]) {
      expect(
        screen.getByRole("columnheader", { name: column }),
      ).toBeInTheDocument();
    }
    expect(screen.getAllByTestId("triad-discrepancy-row")).toHaveLength(2);
    expect(
      screen.queryByText(/Penalty clause is vague/),
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/English message/)).not.toBeInTheDocument();
  });

  it("writes the amount discrepancy in es-ES from structured fields", () => {
    render(<TriadDiscrepancies projectId="p1" alerts={[amount]} />);
    const text = (
      screen.getByTestId("triad-discrepancy-row").textContent ?? ""
    ).replace(/[\u00a0\u202f]/g, " ");
    expect(text).toContain(
      "El presupuesto (15.350.000 €) supera el precio del contrato (14.800.000 €) en un 3,7 %.",
    );
    expect(text).toContain("Importe");
  });

  it("shows the Provisional badge only for provisional advisories", () => {
    render(<TriadDiscrepancies projectId="p1" alerts={[amount, deadline]} />);
    const [firm, provisional] = screen.getAllByTestId("triad-discrepancy-row");
    expect(
      within(firm).getByTestId("triad-discrepancy-state"),
    ).toHaveTextContent("Detectada");
    expect(
      within(provisional).getByTestId("triad-discrepancy-state"),
    ).toHaveTextContent("Provisional");
  });

  it("shows the empty state when there are no cross-document discrepancies", () => {
    render(<TriadDiscrepancies projectId="p1" alerts={[reviewFinding]} />);
    expect(screen.getByTestId("triad-discrepancies-empty")).toHaveTextContent(
      NO_DISCREPANCIES_MESSAGE,
    );
    expect(NO_DISCREPANCIES_MESSAGE).toBe(
      "No se han detectado discrepancias entre los documentos analizados.",
    );
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("does not claim 'no discrepancies' while alerts are unknown", () => {
    render(<TriadDiscrepancies projectId="p1" alerts={null} loading />);
    expect(
      screen.queryByText(NO_DISCREPANCIES_MESSAGE),
    ).not.toBeInTheDocument();
    expect(screen.getByText(/Cargando discrepancias/)).toBeInTheDocument();
  });
});
