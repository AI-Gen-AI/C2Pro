import { describe, expect, it } from "vitest";
import { sectionTitleEs } from "./section-titles";

describe("sectionTitleEs", () => {
  it.each([
    ["/projects/p1", "Resumen"],
    ["/projects/p1/coherence", "Coherencia"],
    ["/projects/p1/evidence", "Evidencia"],
    ["/projects/p1/review", "Revisión"],
    ["/projects/p1/schedule/changes", "Plazos y cambios"],
    ["/projects/p1/schedule/milestones", "Plazos y cambios"],
    ["/projects/p1/changes/d1/r1", "Plazos y cambios"],
    ["/projects/p1/documents/d1/n4-findings", "Documentos"],
    ["/projects/p1/unknown", "Proyecto"],
    ["/projects", "Proyectos"],
    ["/dashboard", "Panel"],
    [null, "Panel"],
  ])("%s -> %s", (path, title) => expect(sectionTitleEs(path)).toBe(title));
});
