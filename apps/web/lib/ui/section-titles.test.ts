import { describe, expect, it } from "vitest";
import { sectionTitleEs } from "./section-titles";

describe("sectionTitleEs", () => {
  it.each([
    ["/projects/p1", "Resumen"],
    ["/projects/p1/coherence", "Coherencia"],
    ["/projects/p1/evidence", "Evidencia"],
    ["/projects/p1/review", "Revisión"],
    ["/projects/p1/documents/d1/n4-findings", "Documentos"],
    ["/projects/p1/unknown", "Proyecto"],
    ["/projects", "Proyectos"],
    ["/dashboard", "Dashboard"],
    [null, "Dashboard"],
  ])("%s -> %s", (path, title) => expect(sectionTitleEs(path)).toBe(title));
});
