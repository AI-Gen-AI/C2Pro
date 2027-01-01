import { describe, expect, it } from "vitest";
import { isMarketingPath } from "@/lib/marketing-routes";

describe("marketing routes", () => {
  it("reconoce las dos portadas", () => {
    expect(isMarketingPath("/")).toBe(true);
    expect(isMarketingPath("/en")).toBe(true);
  });

  it("no confunde la app, la demo ni el acceso con la portada", () => {
    for (const path of ["/projects", "/dashboard", "/demo/coherence-v1", "/sign-in", "/en/algo"]) {
      expect(isMarketingPath(path), path).toBe(false);
    }
  });

  it("sin ruta no hay portada", () => {
    expect(isMarketingPath(null)).toBe(false);
  });
});
