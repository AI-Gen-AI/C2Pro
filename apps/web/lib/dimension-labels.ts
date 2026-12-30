/** Spanish names for coherence dimensions reported by the backend as codes or lowercase words. */
const DIMENSION_LABELS: Record<string, string> = {
  scope: "alcance",
  budget: "presupuesto",
  quality: "calidad",
  technical: "técnico",
  legal: "legal",
  time: "plazo",
  schedule: "cronograma",
  contract: "contrato",
};

export function dimensionLabel(value: string): string {
  return DIMENSION_LABELS[value.trim().toLowerCase()] ?? value;
}

export function dimensionList(values: readonly string[]): string {
  return values.map(dimensionLabel).join(", ");
}
