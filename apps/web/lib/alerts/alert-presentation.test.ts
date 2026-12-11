import { describe, expect, it } from "vitest";
import {
  alertSeverityPresentation,
  alertStatusLabel,
  hasActiveScoreWithheldAlert,
  isInternalIdentifier,
} from "./alert-presentation";

describe("alert presentation (JV1-A30d)", () => {
  it("labels every backend and review status in Spanish, unknown values included", () => {
    expect(alertStatusLabel("open")).toBe("Pendiente");
    expect(alertStatusLabel("pending")).toBe("Pendiente");
    expect(alertStatusLabel("acknowledged")).toBe("Aprobada");
    expect(alertStatusLabel("approved")).toBe("Aprobada");
    expect(alertStatusLabel("resolved")).toBe("Resuelta");
    expect(alertStatusLabel("dismissed")).toBe("Rechazada");
    expect(alertStatusLabel("rejected")).toBe("Rechazada");
    expect(alertStatusLabel("pending__AUDIT_INCOMPLETE__")).toBe("Estado desconocido");
    expect(alertStatusLabel(undefined)).toBe("Estado desconocido");
  });

  it("never presents an unassessed or unknown severity as a level", () => {
    expect(alertSeverityPresentation({ severity: "low", severityStatus: "UNASSESSED" })).toEqual({
      label: "Sin evaluar",
      level: null,
      status: "UNASSESSED",
    });
    expect(alertSeverityPresentation({ severity: "ultra" }).label).toBe("Sin evaluar");
    expect(
      alertSeverityPresentation({ severity: "low", severityStatus: "PROPOSED_UNVALIDATED", severityProposed: null })
        .label,
    ).toBe("Sin evaluar");
    expect(
      alertSeverityPresentation({ severity: "low", severityStatus: "PROPOSED_UNVALIDATED", severityProposed: "high" })
        .label,
    ).toBe("Propuesta (IA): Alta");
    expect(alertSeverityPresentation({ severity: "HIGH" }).label).toBe("Alta");
  });

  it("detects UUIDs and internal sentinels but not human clause references", () => {
    expect(isInternalIdentifier("f5368a4f-1111-4111-8111-111111111111")).toBe(true);
    expect(isInternalIdentifier("__AUDIT_INCOMPLETE__")).toBe(true);
    expect(isInternalIdentifier("12.3")).toBe(false);
  });

  it("treats only an unresolved, undismissed AUDIT_INCOMPLETE alert as withholding the score", () => {
    expect(hasActiveScoreWithheldAlert([{ rule_code: "AUDIT_INCOMPLETE", status: "open" }])).toBe(true);
    expect(hasActiveScoreWithheldAlert([{ rule_code: "AUDIT_INCOMPLETE", status: "acknowledged" }])).toBe(true);
    expect(hasActiveScoreWithheldAlert([{ rule_code: "AUDIT_INCOMPLETE", status: "resolved" }])).toBe(false);
    expect(hasActiveScoreWithheldAlert([{ rule_code: "AUDIT_INCOMPLETE", status: "dismissed" }])).toBe(false);
    expect(hasActiveScoreWithheldAlert([{ rule_code: "DET-BUD-SUM", status: "open" }])).toBe(false);
    expect(hasActiveScoreWithheldAlert(undefined)).toBe(false);
  });
});

describe("isSystemGatingAlert (F5)", () => {
  it("matches the AUDIT_INCOMPLETE rule and the withheld message, never a contract finding", async () => {
    const { isSystemGatingAlert } = await import("./alert-presentation");
    expect(isSystemGatingAlert({ rule_code: "AUDIT_INCOMPLETE" })).toBe(true);
    expect(isSystemGatingAlert({ message: "Coherence Score withheld: missing dimensions SCOPE" })).toBe(true);
    expect(isSystemGatingAlert({ rule_code: "AI_EXTRACTED", message: "Penalty without cap" })).toBe(false);
    expect(isSystemGatingAlert(null)).toBe(false);
  });
});
