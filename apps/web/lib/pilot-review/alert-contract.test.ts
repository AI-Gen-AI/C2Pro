import { describe, expect, it } from "vitest";
import { provisionalAlertFields } from "./alert-contract";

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
