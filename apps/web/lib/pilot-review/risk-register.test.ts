import { describe, expect, it } from "vitest";
import type { ReviewFindingResponse } from "@/lib/api/generated/models";
import { normalizeFinding, type PilotFinding } from "./findings";
import { NO_FILTERS, applyFilters, rowStatus, severityChipCounts, sortRows } from "./risk-register";

function f(ordinal: number, severity: string, control: string, type = "RIESGO", citation = "VERIFIED_EXACT"): PilotFinding {
  return normalizeFinding({
    ordinal, source_item_id: `i${ordinal}`, finding_id: `f${ordinal}`,
    risk: {
      title: `Cláusula ${ordinal}`, description: "d", severity_proposed: severity, severity_status: "PROPOSED_UNVALIDATED",
      finding_type: type, epc_control_id: control, negotiation_ask: "a",
      verification_citations: [{ text: "t", status: citation, claimed_page: 3, actual_page: 3, original_spans: [] }],
    },
    current: null, history: [],
  } as unknown as ReviewFindingResponse);
}

describe("risk register rules", () => {
  it("derives the row status: gated, proposed, confirmed, dismissed", () => {
    expect(rowStatus(f(0, "CRITICAL", "EPC-01"))).toBe("NEEDS_DECISION");
    expect(rowStatus(f(1, "LOW", "EPC-01", "INCOHERENCIA"))).toBe("NEEDS_DECISION");
    expect(rowStatus(f(2, "LOW", "EPC-01", "RIESGO", "NOT_VERIFIED"))).toBe("NEEDS_DECISION");
    expect(rowStatus(f(3, "LOW", "EPC-01"))).toBe("PROPOSED");
    expect(rowStatus({ ...f(0, "CRITICAL", "EPC-01"), decision: "CONFIRMED" })).toBe("CONFIRMED");
    expect(rowStatus({ ...f(0, "CRITICAL", "EPC-01"), decision: "REJECTED" })).toBe("DISMISSED");
  });

  it("chip counts ignore the severity filter itself but respect the others", () => {
    const list = [f(0, "HIGH", "EPC-01"), f(1, "HIGH", "EPC-02"), f(2, "LOW", "EPC-02")];
    const counts = severityChipCounts(list, { ...NO_FILTERS, severities: ["BAJA"], control: "EPC-02" });
    expect(counts).toMatchObject({ ALTA: 1, BAJA: 1, CRITICA: 0, MEDIA: 0 });
  });

  it("searches without accents or case and combines filters", () => {
    const list = [f(5, "HIGH", "EPC-12"), f(6, "HIGH", "EPC-13")];
    expect(applyFilters(list, { ...NO_FILTERS, query: "CLAUSULA 6" }).map((x) => x.ordinal)).toEqual([6]);
    expect(applyFilters(list, { ...NO_FILTERS, control: "EPC-12", severities: ["ALTA"] })).toHaveLength(1);
  });

  it("sorts by severity, control and ordinal by default and the gated first on request", () => {
    const list = [f(0, "LOW", "EPC-01"), f(1, "HIGH", "EPC-03"), f(2, "HIGH", "EPC-02"), f(3, "LOW", "EPC-05", "INCOHERENCIA")];
    expect(sortRows(list).map((x) => x.ordinal)).toEqual([2, 1, 0, 3]);
    expect(sortRows(list, undefined, { gatedFirst: true })[0].ordinal).toBe(3);
  });
});
