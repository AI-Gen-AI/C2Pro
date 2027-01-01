import { describe, expect, it } from "vitest";
import { friendlyError, statusLabelEs, technicalText } from "./user-messages";

describe("friendlyError", () => {
  it("never shows the raw backend or network text", () => {
    for (const raw of ["Connection refused", "INVALID", "Request failed with status code 502", "Failed to fetch"]) {
      const message = friendlyError(new Error(raw), "No se pudo guardar");
      expect(message).toMatch(/^No se pudo guardar\./);
      expect(message).not.toContain(raw);
    }
  });
  it("maps the HTTP status to Spanish guidance", () => {
    expect(friendlyError({ status: 403 }, "X")).toContain("permiso");
    expect(friendlyError(new Error("Request failed with status code 409"), "X")).toContain("han cambiado");
    expect(friendlyError({ response: { status: 503 } }, "X")).toContain("servidor");
    expect(friendlyError(new Error("Network Error"), "X")).toContain("conexión");
  });
  it("technicalText keeps the raw text for diagnostics", () => {
    expect(technicalText(new Error("boom"))).toBe("boom");
    expect(technicalText(undefined)).toBeNull();
  });
});

describe("statusLabelEs", () => {
  it("translates known statuses and hides unknown codes", () => {
    expect(statusLabelEs("active")).toBe("Activo");
    expect(statusLabelEs("approve")).toBe("Sin clasificar");
    expect(statusLabelEs(null)).toBe("Sin clasificar");
  });
});
