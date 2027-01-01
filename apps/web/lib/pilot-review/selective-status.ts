/** "Análisis completado · N decisiones pendientes": what a B1 contract says instead of "pendiente de aprobación". */
export function selectiveStatusLabel(pendingDecisions: number | null | undefined): string {
  if (typeof pendingDecisions !== "number") return "Análisis completado";
  if (pendingDecisions === 0) return "Análisis completado · sin decisiones pendientes";
  return `Análisis completado · ${pendingDecisions} ${pendingDecisions === 1 ? "decisión pendiente" : "decisiones pendientes"}`;
}
