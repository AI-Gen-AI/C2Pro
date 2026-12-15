/** Spanish labels for project types (backend values stay as the option values). */
export const PROJECT_TYPE_OPTIONS_ES = [
  { value: "epc", label: "EPC" },
  { value: "civil", label: "Obra civil" },
  { value: "building", label: "Edificación" },
  { value: "maritime", label: "Marítimo" },
  { value: "chemical", label: "Químico" },
  { value: "energy", label: "Energía" },
  { value: "municipal", label: "Municipal" },
  { value: "oil_gas", label: "Petróleo y gas" },
  { value: "mining", label: "Minería" },
] as const;

export function projectTypeLabelEs(value: string | null | undefined): string {
  if (!value) return "—";
  return PROJECT_TYPE_OPTIONS_ES.find((option) => option.value === value)?.label ?? value;
}

const CATEGORY_LABEL_ES: Record<string, string> = {
  scope: "Alcance",
  budget: "Presupuesto",
  quality: "Calidad",
  technical: "Técnico",
  tech: "Técnico",
  legal: "Legal",
  time: "Plazo",
  schedule: "Cronograma",
  contract: "Contrato",
  coherence: "Coherencia",
  procurement: "Compras",
  commercial: "Comercial",
  financial: "Financiero",
  risk: "Riesgo",
  other: "Otros",
};

/** Spanish name of an alert/coherence category; unknown values are title-cased rather than shown as codes. */
export function categoryLabelEs(value: string | null | undefined): string {
  if (!value) return "Sin categoría";
  const key = value.trim().toLowerCase();
  return CATEGORY_LABEL_ES[key] ?? value.replace(/[_-]+/g, " ").replace(/^./, (c) => c.toUpperCase());
}

const DOCUMENT_TYPE_LABEL_ES: Record<string, string> = {
  contract: "Contrato",
  budget: "Presupuesto",
  schedule: "Cronograma",
  technical_spec: "Especificación técnica",
  pdf: "PDF",
  other: "Otro",
};

export function documentTypeLabel(value: string | null | undefined): string {
  if (!value) return "Otro";
  return DOCUMENT_TYPE_LABEL_ES[value.trim().toLowerCase()] ?? value;
}
