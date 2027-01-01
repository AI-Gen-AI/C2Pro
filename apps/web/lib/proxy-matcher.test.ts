import { describe, expect, it } from "vitest";
import { isExcludedFromProxy } from "@/lib/proxy-matcher";

describe("proxy matcher", () => {
  it("deja fuera los ficheros de rastreo y la imagen social", () => {
    for (const path of [
      "/robots.txt",
      "/sitemap.xml",
      "/opengraph-image",
      "/favicon.ico",
      "/_next/static/chunk.js",
    ]) {
      expect(isExcludedFromProxy(path), path).toBe(true);
    }
  });

  it("sigue protegiendo las rutas de la aplicación", () => {
    for (const path of [
      "/dashboard",
      "/projects",
      "/projects/abc/documents",
      "/api/proxy/projects",
      "/settings",
    ]) {
      expect(isExcludedFromProxy(path), path).toBe(false);
    }
  });

  it("deja fuera las rutas públicas que ya lo estaban", () => {
    for (const path of ["/", "/demo/coherence-v1", "/sign-in", "/sign-up"]) {
      expect(isExcludedFromProxy(path), path).toBe(true);
    }
  });
});
