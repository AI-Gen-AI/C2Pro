/** Spanish name of the section the user is on, for the page header (never the English "Dashboard"). */
const PROJECT_SECTIONS: Record<string, string> = {
  coherence: "Coherencia",
  documents: "Documentos",
  evidence: "Evidencia",
  changes: "Plazos y cambios",
  schedule: "Plazos y cambios",
  alerts: "Alertas",
  review: "Revisión",
  stakeholders: "Partes interesadas",
  wbs: "WBS",
  analysis: "Salud",
  budget: "Presupuesto",
  report: "Informes",
  settings: "Ajustes",
  raci: "RACI",
};

export function sectionTitleEs(pathname: string | null | undefined): string {
  const path = pathname ?? "";
  const project = /^\/projects\/[^/]+(?:\/([^/]+))?/.exec(path);
  if (project) return project[1] ? PROJECT_SECTIONS[project[1]] ?? "Proyecto" : "Resumen";
  if (/^\/projects\/?$/.test(path)) return "Proyectos";
  return "Panel"; // the sidebar entry of the projects overview keeps its name
}
