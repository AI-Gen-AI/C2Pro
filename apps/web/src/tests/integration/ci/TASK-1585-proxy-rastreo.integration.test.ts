/**
 * TASK-1585: los ficheros de rastreo no pueden pasar por el proxy de Clerk.
 *
 * Se lee el matcher del propio `proxy.ts` (Next exige el literal ahí) para
 * probar el patrón real, sin cargar Clerk.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

function proxyMatcher(): RegExp {
  const source = readFileSync(resolve(process.cwd(), "proxy.ts"), "utf8");
  const literal = source.match(/matcher:\s*\[\s*("(?:[^"\\]|\\.)*")/);
  if (!literal) throw new Error("proxy.ts no declara un matcher literal");
  return new RegExp(`^${JSON.parse(literal[1])}$`);
}

describe("TASK-1585 - robots.txt y sitemap.xml fuera del proxy", () => {
  it("[TASK-1585-01] deja fuera los ficheros de rastreo y la imagen social", () => {
    const matcher = proxyMatcher();
    for (const path of [
      "/robots.txt",
      "/sitemap.xml",
      "/opengraph-image",
      "/favicon.ico",
      "/_next/static/chunk.js",
    ]) {
      expect(matcher.test(path), path).toBe(false);
    }
  });

  it("[TASK-1585-02] sigue interceptando las rutas de la aplicación", () => {
    const matcher = proxyMatcher();
    for (const path of [
      "/dashboard",
      "/projects",
      "/projects/abc/documents",
      "/api/proxy/projects",
      "/settings",
    ]) {
      expect(matcher.test(path), path).toBe(true);
    }
  });

  it("[TASK-1585-03] mantiene fuera las rutas públicas que ya lo estaban", () => {
    const matcher = proxyMatcher();
    for (const path of ["/", "/demo/coherence-v1", "/sign-in", "/sign-up"]) {
      expect(matcher.test(path), path).toBe(false);
    }
  });
});
