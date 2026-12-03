import { describe, expect, it } from "vitest";
import { findingSeverityPresentation } from "./CompactReviewFindings";

describe("compact review severity presentation", () => {
  it("attributes a valid proposal to AI in upper case, never as validated", () => {
    expect(findingSeverityPresentation({ severity_proposed: "HIGH" })).toEqual(
      { value: "ALTA", label: "Severidad propuesta (IA): ALTA" },
    );
    expect(findingSeverityPresentation({ severity_proposed: "MEDIUM", severity_status: "PROPOSED_UNVALIDATED" }).label)
      .toBe("Severidad propuesta (IA): MEDIA");
    expect(findingSeverityPresentation({ severity_proposed: "LOW" }).label).toBe("Severidad propuesta (IA): BAJA");
    expect(findingSeverityPresentation({ severity_proposed: "CRITICAL" }).label).toBe("Severidad propuesta (IA): CRÍTICA");
  });

  it("shows Sin evaluar when the proposal is missing, invalid or withheld by the server", () => {
    for (const risk of [
      {},
      { severity_proposed: null },
      { severity_proposed: "SEVERE" },
      { severity_proposed: 3 },
      { severity_proposed: "HIGH", severity_status: "UNASSESSED" },
      { severity_proposed: null, severity_status: "UNASSESSED", severity: "HIGH" },
    ]) {
      expect(findingSeverityPresentation(risk)).toEqual({ value: "Sin evaluar", label: "Sin evaluar" });
    }
  });
});
