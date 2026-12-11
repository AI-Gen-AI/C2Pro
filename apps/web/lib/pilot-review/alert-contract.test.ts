import { describe, expect, it } from "vitest";
import { alertToFinding, provisionalAlertFields } from "./alert-contract";

describe("provisionalAlertFields (B1 contract)", () => {
  it("reads control, type, ask and verified quotes from alert_metadata", () => {
    const fields = provisionalAlertFields({
      approval_status: "PENDING",
      severity_status: "PROPOSED_UNVALIDATED",
      alert_metadata: {
        epc_control_id: "EPC-07",
        finding_type: "RIESGO",
        negotiation_ask: "Limitar la responsabilidad al 100% del precio",
        quotes: [{ text: "Responsabilidad ilimitada.", page: 12, status: "PAGE_CORRECTED", start: 5, end: 30 }],
      },
      finding_source: { review_document_id: "doc-9" },
    });
    expect(fields.aiProposed).toBe(true);
    expect(fields.controlId).toBe("EPC-07");
    expect(fields.findingType).toBe("RIESGO");
    expect(fields.negotiationAsk).toContain("100%");
    expect(fields.quotes?.[0]).toMatchObject({ page: 12, status: "PAGE_CORRECTED", pageConfirmed: true, spans: [{ page: 12, start: 5, end: 30 }] });
    expect(fields.quoteDocumentId).toBe("doc-9");
  });
  it("an ordinary alert (no metadata) is not an AI proposal", () => {
    const fields = provisionalAlertFields({ approval_status: "PENDING", severity_status: "ASSESSED" });
    expect(fields.aiProposed).toBe(false);
    expect(fields.controlId).toBeNull();
    expect(fields.quotes).toBeUndefined();
  });
  it("never treats a NOT_VERIFIED quote's page as confirmed", () => {
    const fields = provisionalAlertFields({
      severity_status: "PROPOSED_UNVALIDATED",
      alert_metadata: { epc_control_id: "EPC-01", quotes: [{ text: "x", page: 3, status: "NOT_VERIFIED" }] },
    });
    expect(fields.quotes?.[0].pageConfirmed).toBe(false);
  });
});

describe("alertToFinding (Resumen source, B1 alerts)", () => {
  const base = {
    id: "a-1",
    message: "Responsabilidad sin límite",
    approval_status: "PENDING",
    severity_status: "PROPOSED_UNVALIDATED",
    alert_metadata: {
      epc_control_id: "EPC-07",
      finding_type: "RIESGO",
      negotiation_ask: "Limitar al 100%",
      severity_proposed: "critical",
      finding_hash: "h1",
      quotes: [{ text: "Sin límite.", page: 4, status: "VERIFIED_EXACT" }],
    },
  };
  it("maps a global-review alert to a finding with the alert id", () => {
    const finding = alertToFinding(base, 0);
    expect(finding).toMatchObject({ id: "a-1", severity: "CRITICA", controlId: "EPC-07", type: "RIESGO", decision: null, raw: null });
    expect(finding?.quotes[0]).toMatchObject({ page: 4, pageConfirmed: true });
  });
  it("maps approval_status to the decision", () => {
    expect(alertToFinding({ ...base, approval_status: "APPROVED" }, 0)?.decision).toBe("CONFIRMED");
    expect(alertToFinding({ ...base, approval_status: "REJECTED" }, 0)?.decision).toBe("REJECTED");
  });
  it("carries who accepted a confirmed finding (ADR-034 Enmienda 1)", () => {
    const auto = alertToFinding({ ...base, approval_status: "APPROVED", acceptance_source: "AUTO_C2PRO" }, 0);
    expect(auto).toMatchObject({ decision: "CONFIRMED", acceptanceSource: "AUTO_C2PRO" });
    expect(alertToFinding({ ...base, approval_status: "APPROVED", acceptance_source: "HUMAN" }, 0)?.acceptanceSource).toBe("HUMAN");
    // Absent on legacy rows, never inferred for a pending or dismissed finding, unknown values are dropped.
    expect(alertToFinding({ ...base, approval_status: "APPROVED" }, 0)?.acceptanceSource).toBeNull();
    expect(alertToFinding({ ...base, acceptance_source: "AUTO_C2PRO" }, 0)?.acceptanceSource).toBeNull();
    expect(alertToFinding({ ...base, approval_status: "APPROVED", acceptance_source: "ROBOT" }, 0)?.acceptanceSource).toBeNull();
  });
  it("ignores ordinary alerts without B1 metadata", () => {
    expect(alertToFinding({ id: "a-2", message: "x", severity_status: "ASSESSED" }, 0)).toBeNull();
  });
});

describe("F6 quotes[].boxes (optional OCR word boxes)", () => {
  it("keeps valid normalised boxes and drops malformed ones", async () => {
    const { alertToFinding } = await import("./alert-contract");
    const finding = alertToFinding({
      id: "a1", message: "x", approval_status: "PENDING",
      alert_metadata: {
        epc_control_id: "EPC-01", finding_type: "RIESGO",
        quotes: [{ text: "q", page: 3, status: "VERIFIED_EXACT", boxes: [
          { page: 3, x0: 0.1, y0: 0.2, x1: 0.6, y1: 0.3 },
          { page: 3, x0: 0.6, y0: 0.2, x1: 0.1, y1: 0.3 },
          { page: 3, x0: -1, y0: 0, x1: 0.5, y1: 0.5 },
        ] }],
      },
    }, 0);
    expect(finding?.quotes[0].boxes).toEqual([{ page: 3, x0: 0.1, y0: 0.2, x1: 0.6, y1: 0.3 }]);
  });
});
