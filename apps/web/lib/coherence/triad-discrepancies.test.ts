import { describe, expect, it } from "vitest";
import type { AlertResponse } from "@/lib/api/generated/models";
import {
  buildTriadDiscrepancies,
  categoryHasEvidence,
  formatDate,
  formatMoney,
  formatPercent,
  isCoherenceEngineAlert,
  isTriadAlert,
} from "@/lib/coherence/triad-discrepancies";

const nbsp = (text: string) => text.replace(/[\u00a0\u202f]/g, " ");

function alert(
  overrides: Partial<AlertResponse> & { rule_code: string },
): AlertResponse {
  return {
    id: overrides.id ?? overrides.rule_code,
    project_id: "p1",
    tenant_id: "t1",
    category: "BUDGET",
    severity: "medium",
    message: "English engine message",
    status: "open",
    created_at: "2026-12-15T10:00:00Z",
    ...overrides,
  } as AlertResponse;
}

const AMOUNT = alert({
  rule_code: "DET-CRS-NEGMARGIN",
  severity: "high",
  message:
    "budget_total (15,350,000) exceeds contract_total (14,800,000) by 3.7%",
  coherence_facts: {
    kind: "AMOUNT",
    contract_total: 14_800_000,
    budget_total: 15_350_000,
    delta: 550_000,
    currency: "EUR",
  },
  detection_evidence: {
    contract_source: {
      family: "contract",
      document_id: "doc-c",
      revision_id: "rev-c",
    },
    structured_sources: [
      {
        family: "budget",
        document_id: "doc-b",
        revision_id: "rev-b",
        source_locator: "Presupuesto!B9",
        blob_sha256: "abc",
      },
    ],
  },
});

const SCOPE = alert({
  rule_code: "ADV-SCOPE-EXCLUSION-PROVISIONAL",
  category: "SCOPE",
  coherence_facts: { kind: "SCOPE", item: "Operación y mantenimiento año 1" },
  source_clause_id: "clause-1",
  detection_evidence: {
    source_document_id: "doc-c",
    quote: "Se excluye la operación y mantenimiento tras la entrega.",
  },
});

const DEADLINE = alert({
  rule_code: "ADV-SCHDEAD-PROVISIONAL",
  category: "TIME",
  coherence_facts: {
    kind: "DEADLINE",
    contract_deadline: "2027-12-26",
    schedule_end: "2028-02-04",
    days_late: 40,
    duration_days: 300,
    start: "2027-03-01",
    start_basis: "SUBMITTED_COMMENCEMENT",
  },
  detection_evidence: {
    structured_sources: [
      {
        family: "schedule",
        document_id: "doc-s",
        revision_id: "rev-s",
        source_locator: "Cronograma!4",
      },
    ],
  },
});

const MILESTONE = alert({
  rule_code: "ADV-MILESTONE-MISSING-PROVISIONAL",
  category: "TIME",
  coherence_facts: { kind: "MILESTONE", milestone: "M-2" },
});

describe("triad alert identification", () => {
  it("identifies triad alerts by rule code, never by message text", () => {
    expect(isTriadAlert({ rule_code: "DET-CRS-NEGMARGIN" })).toBe(true);
    expect(isTriadAlert({ rule_id: "ADV-SCHDEAD-PROVISIONAL" })).toBe(true);
    expect(isTriadAlert({ rule_code: "R-SCOPE-CLARITY-01" })).toBe(false);
    const lookalike = alert({
      rule_code: "AI_EXTRACTED",
      message: "budget_total exceeds contract_total by 3.7%",
    });
    expect(buildTriadDiscrepancies([lookalike], "p1")).toEqual([]);
  });

  it("only coherence-engine alerts (not review findings) feed the distribution", () => {
    expect(isCoherenceEngineAlert({ rule_code: "DET-CRS-CONBUD" })).toBe(true);
    expect(isCoherenceEngineAlert({ rule_code: "R-RESPONSIBILITY-01" })).toBe(
      true,
    );
    expect(isCoherenceEngineAlert({ rule_code: "AI_EXTRACTED" })).toBe(false);
    expect(
      isCoherenceEngineAlert({
        rule_code: "DET-X",
        finding_source: { quote: "q" },
      }),
    ).toBe(false);
  });
});

describe("es-ES formatting", () => {
  it("formats money, percentages and dates", () => {
    expect(nbsp(formatMoney(15_350_000, "EUR"))).toBe("15.350.000 €");
    expect(nbsp(formatMoney(1_200, "EUR"))).toBe("1.200 €");
    expect(nbsp(formatPercent(0.037))).toBe("3,7 %");
    expect(formatDate("2027-12-26")).toBe("26/12/2027");
  });

  it("never invents a currency", () => {
    expect(formatMoney(15_350_000, null)).toBe("15.350.000");
  });
});

describe("buildTriadDiscrepancies", () => {
  const rows = buildTriadDiscrepancies(
    [
      MILESTONE,
      alert({
        rule_code: "R-SCOPE-CLARITY-01",
        message: "Clause is ambiguous",
      }),
      DEADLINE,
      SCOPE,
      AMOUNT,
      alert({
        rule_code: "DET-CRS-CONBUD",
        status: "resolved",
        coherence_facts: AMOUNT.coherence_facts,
      }),
    ],
    "p1",
  );

  it("keeps only active cross-document alerts, most severe first", () => {
    expect(rows.map((r) => r.kind)).toEqual([
      "Importe",
      "Plazo",
      "Alcance",
      "Hito",
    ]);
    expect(rows[0].severityLabel).toBe("Alta");
  });

  it("builds the Spanish text from structured fields", () => {
    const [amount, deadline, scope, milestone] = rows;
    expect(nbsp(amount.sentence)).toBe(
      "El presupuesto (15.350.000 €) supera el precio del contrato (14.800.000 €) en un 3,7 %.",
    );
    expect(nbsp(amount.contractText)).toBe("Precio del contrato: 14.800.000 €");
    expect(nbsp(amount.otherText)).toBe("Presupuesto: 15.350.000 €");
    expect(nbsp(amount.difference)).toBe("+550.000 € (3,7 %)");
    expect(deadline.difference).toBe("40 días de retraso");
    expect(deadline.sentence).toContain("04/02/2028");
    expect(deadline.sentence).toContain("26/12/2027");
    expect(deadline.contractText).toContain("300 días");
    expect(scope.otherText).toBe(
      "Partida del presupuesto: Operación y mantenimiento año 1",
    );
    expect(scope.contractText).toContain("Se excluye la operación");
    expect(milestone.sentence).toBe(
      "El hito M-2 exigido por el contrato no aparece en el cronograma presentado.",
    );
    for (const row of rows)
      expect(row.sentence).not.toMatch(
        /exceeds|Provisional schedule|budget_total/,
      );
  });

  it("marks provisional advisories and not deterministic findings", () => {
    const [amount, deadline, scope, milestone] = rows;
    expect(amount.provisional).toBe(false);
    expect(amount.stateLabel).toBe("Detectada");
    for (const row of [deadline, scope, milestone]) {
      expect(row.provisional).toBe(true);
      expect(row.stateLabel).toBe("Provisional");
    }
  });

  it("links to the contract and to the Excel row from existing evidence", () => {
    const [amount, deadline, scope] = rows;
    expect(amount.contractLink?.href).toBe(
      "/projects/p1/evidence?documentId=doc-c&revisionId=rev-c",
    );
    expect(amount.excelLinks[0]).toEqual({
      label: "Ver fila del Excel",
      href: "/projects/p1/evidence?documentId=doc-b&revisionId=rev-b&locator=Presupuesto!B9&expectedHash=abc".replace(
        "Presupuesto!B9",
        encodeURIComponent("Presupuesto!B9"),
      ),
    });
    expect(deadline.excelLinks).toHaveLength(1);
    expect(deadline.contractLink).toBeNull();
    expect(scope.contractLink?.href).toBe(
      "/projects/p1/evidence?documentId=doc-c&highlightId=clause-1",
    );
  });

  it("falls back to the original message when an alert has no structured facts", () => {
    const [row] = buildTriadDiscrepancies(
      [
        alert({
          rule_code: "DET-CRS-CONBUD",
          message: "Descuadre contrato vs presupuesto",
        }),
      ],
      "p1",
    );
    expect(row.sentence).toBe("Descuadre contrato vs presupuesto");
    expect(row.difference).toBe("—");
  });
});

describe("categoryHasEvidence", () => {
  it("treats null and the 0 placeholder as no evidence", () => {
    expect(categoryHasEvidence(null)).toBe(false);
    expect(categoryHasEvidence(undefined)).toBe(false);
    expect(categoryHasEvidence(0)).toBe(false);
    expect(categoryHasEvidence(5)).toBe(true);
    expect(categoryHasEvidence(82)).toBe(true);
  });
});
