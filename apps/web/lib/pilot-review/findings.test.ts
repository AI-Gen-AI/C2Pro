import { describe, expect, it } from "vitest";
import type { ReviewFindingResponse } from "@/lib/api/generated/models";
import {
  compareFindings,
  controlStatusTable,
  countBySeverity,
  groupByControl,
  normalizeFinding,
  needsDecision,
  topFindings,
  type PilotFinding,
} from "./findings";
import { EPC_CONTROLS } from "./epc-controls";

function raw(ordinal: number, risk: Record<string, unknown>, action?: string): ReviewFindingResponse {
  return {
    ordinal,
    source_item_id: `item-${ordinal}`,
    finding_id: `f-${ordinal}`,
    risk,
    current: action ? ({ action } as ReviewFindingResponse["current"]) : null,
    history: [],
  } as ReviewFindingResponse;
}

function make(ordinal: number, severity: string, control: string | null, extra: Record<string, unknown> = {}) {
  return normalizeFinding(
    raw(ordinal, {
      title: `Hallazgo ${ordinal}`,
      description: `Descripción ${ordinal}. Segunda frase.`,
      severity_proposed: severity,
      severity_status: "PROPOSED_UNVALIDATED",
      finding_type: "RIESGO",
      epc_control_id: control,
      negotiation_ask: `Pedir ${ordinal}`,
      ...extra,
    }),
  );
}

describe("normalizeFinding", () => {
  it("reads severity, type, control, ask and quotes from the free-form risk", () => {
    const finding = normalizeFinding(
      raw(3, {
        title: "Penalización sin tope",
        description: "Texto largo. Otra frase.",
        severity_proposed: "HIGH",
        finding_type: "INCOHERENCIA",
        epc_control_id: "EPC-05",
        negotiation_ask: "Fijar un tope del 10%",
        source_quote: "Las penalizaciones no tendrán límite.",
        supporting_quotes: ["El tope será del 10%."],
        verification_citations: [
          { text: "Las penalizaciones no tendrán límite.", status: "VERIFIED_EXACT", claimed_page: 4, actual_page: 5,
            original_spans: [{ page: 5, start: 10, end: 48 }] },
          { text: "El tope será del 10%.", status: "NOT_VERIFIED", claimed_page: 9, actual_page: null, original_spans: [] },
        ],
      }),
    );
    expect(finding.severity).toBe("ALTA");
    expect(finding.type).toBe("INCOHERENCIA");
    expect(finding.controlId).toBe("EPC-05");
    expect(finding.ask).toBe("Fijar un tope del 10%");
    expect(finding.quotes).toHaveLength(2);
    expect(finding.quotes[0]).toMatchObject({ page: 5, status: "VERIFIED_EXACT", spans: [{ page: 5, start: 10, end: 48 }] });
    expect(finding.quotes[1]).toMatchObject({ page: 9, pageConfirmed: false, status: "NOT_VERIFIED" });
    expect(finding.summary).toBe("Texto largo.");
  });

  it("falls back to source_quote and page_number when there are no citations", () => {
    const finding = normalizeFinding(raw(1, { title: "x", source_quote: "cita", page_number: 7, severity_proposed: "LOW" }));
    expect(finding.quotes).toEqual([expect.objectContaining({ text: "cita", page: 7, status: null })]);
    expect(finding.severity).toBe("BAJA");
  });

  it("treats an unknown control or severity as missing, never inventing one", () => {
    const finding = normalizeFinding(raw(1, { title: "x", epc_control_id: "FOO", severity_proposed: "??" }));
    expect(finding.controlId).toBeNull();
    expect(finding.severity).toBeNull();
  });
});

describe("severity order", () => {
  it("sorts CRITICA, ALTA, MEDIA, BAJA, then unassessed, stable by control and ordinal", () => {
    const list = [
      make(1, "LOW", "EPC-01"),
      make(2, "CRITICAL", "EPC-09"),
      make(3, "MEDIUM", "EPC-02"),
      make(4, "HIGH", "EPC-03"),
      make(5, "CRITICAL", "EPC-02"),
      make(6, "??", "EPC-01"),
      make(7, "HIGH", "EPC-03"),
    ];
    const sorted = [...list].sort(compareFindings).map((f) => f.ordinal);
    expect(sorted).toEqual([5, 2, 4, 7, 3, 1, 6]);
  });
});

describe("groupByControl", () => {
  it("keeps severity-sorted findings inside each group and orders groups by their worst severity then control", () => {
    const list = [
      make(1, "LOW", "EPC-01"),
      make(2, "CRITICAL", "EPC-09"),
      make(3, "MEDIUM", "EPC-01"),
      make(4, "HIGH", "EPC-03"),
      make(5, "LOW", null),
    ];
    const groups = groupByControl(list);
    expect(groups.map((g) => g.controlId)).toEqual(["EPC-09", "EPC-03", "EPC-01", null]);
    expect(groups[2].findings.map((f) => f.ordinal)).toEqual([3, 1]);
    expect(groups[0].worst).toBe("CRITICA");
  });
});

describe("controlStatusTable", () => {
  it("always returns the 20 controls: covered, with risk or absent, with the finding count", () => {
    const list = [
      make(1, "HIGH", "EPC-04"),
      make(2, "LOW", "EPC-04"),
      make(3, "HIGH", "EPC-05", { finding_type: "AUSENCIA" }),
      make(4, "MEDIUM", "EPC-05"),
    ];
    const table = controlStatusTable(list);
    expect(table).toHaveLength(20);
    expect(table.map((row) => row.controlId)).toEqual(EPC_CONTROLS.map((c) => c.id));
    expect(table.find((r) => r.controlId === "EPC-04")).toMatchObject({ status: "CON_RIESGO", count: 2 });
    expect(table.find((r) => r.controlId === "EPC-05")).toMatchObject({ status: "AUSENTE", count: 2 });
    // No finding is NOT evidence of coverage.
    expect(table.find((r) => r.controlId === "EPC-01")).toMatchObject({ status: "NO_EVALUADO", count: 0 });
    expect(table.some((r) => r.status === "CUBIERTO")).toBe(false);
  });

  it("never reports Cubierto without backend coverage, and a missing document is not Ausente", () => {
    const table = controlStatusTable([], [
      { controlId: "EPC-02", status: "EN_DOCUMENTO_NO_APORTADO" },
      { controlId: "EPC-03", status: "ALGO_DESCONOCIDO" },
      { controlId: "EPC-04", status: "AUSENTE" },
    ]);
    expect(table.filter((r) => r.status === "CUBIERTO")).toHaveLength(0);
    expect(table.find((r) => r.controlId === "EPC-02")?.status).toBe("NO_EVALUADO");
    expect(table.find((r) => r.controlId === "EPC-03")?.status).toBe("NO_EVALUADO");
    // Ausente needs an absence finding, not a bare coverage flag.
    expect(table.find((r) => r.controlId === "EPC-04")?.status).toBe("NO_EVALUADO");
  });

  it("a finding overrides a backend CONFORME (fail closed)", () => {
    const table = controlStatusTable([make(1, "LOW", "EPC-04")], [{ controlId: "EPC-04", status: "CONFORME" }]);
    expect(table.find((r) => r.controlId === "EPC-04")?.status).toBe("CON_RIESGO");
  });

  it("prefers the backend coverage when it is published", () => {
    const table = controlStatusTable([make(1, "HIGH", "EPC-04")], [
      { controlId: "EPC-04", status: "CONFORME" },
      { controlId: "EPC-16", status: "AUSENTE" },
      { controlId: "EPC-17", status: "NO_APLICA" },
      { controlId: "EPC-18", status: "CONFORME" },
    ]);
    expect(table.find((r) => r.controlId === "EPC-18")?.status).toBe("CUBIERTO");
    expect(table.find((r) => r.controlId === "EPC-04")).toMatchObject({ status: "CON_RIESGO", count: 1 });
    expect(table.find((r) => r.controlId === "EPC-15")?.status).toBe("NO_EVALUADO");
    expect(table.find((r) => r.controlId === "EPC-16")?.status).toBe("NO_EVALUADO");
    expect(table.find((r) => r.controlId === "EPC-17")?.status).toBe("NO_APLICA");
  });
});

describe("counts, top findings and decisions", () => {
  const list = [
    make(1, "CRITICAL", "EPC-01"),
    make(2, "HIGH", "EPC-02"),
    make(3, "HIGH", "EPC-03"),
    make(4, "MEDIUM", "EPC-04"),
    make(5, "LOW", "EPC-05", { finding_type: "INCOHERENCIA" }),
    make(6, "HIGH", "EPC-06"),
    make(7, "HIGH", "EPC-07"),
    make(8, "HIGH", "EPC-08"),
    make(9, "LOW", "EPC-09", { verification_citations: [{ text: "a", status: "NOT_VERIFIED", claimed_page: 1 }] }),
  ];
  it("counts by proposed severity", () => {
    expect(countBySeverity(list)).toEqual({ CRITICA: 1, ALTA: 5, MEDIA: 1, BAJA: 2, SIN_EVALUAR: 0 });
  });
  it("returns the first five CRITICA or ALTA", () => {
    const top = topFindings(list, 5);
    expect(top.map((f) => f.ordinal)).toEqual([1, 2, 3, 6, 7]);
  });
  it("needs a decision when CRITICA, INCOHERENCIA or any quote is NOT_VERIFIED, unless already decided", () => {
    expect(needsDecision(list[0])).toBe(true);
    expect(needsDecision(list[4])).toBe(true);
    expect(needsDecision(list[8])).toBe(true);
    expect(needsDecision(list[3])).toBe(false);
    const decided = normalizeFinding(raw(1, { severity_proposed: "CRITICAL", title: "x" }, "CONFIRMED"));
    expect(needsDecision(decided)).toBe(false);
    expect(list.filter(needsDecision).length).toBe(3);
  });
});

describe("global-review marker", () => {
  it("only global-review findings are filtered by decision; legacy findings carry no marker", () => {
    const legacy: PilotFinding = normalizeFinding(raw(1, { title: "legacy", severity_proposed: "LOW" }));
    expect(legacy.isGlobalReview).toBe(false);
    expect(make(2, "LOW", "EPC-01").isGlobalReview).toBe(true);
  });
});
