/**
 * The 20 generic EPC contract controls the global review checks (ids and names mirror the backend playbook).
 * Presentation only: the backend decides which control a finding belongs to.
 */
export interface EpcControl {
  id: string;
  name: string;
}

export const EPC_CONTROLS: readonly EpcControl[] = [
  { id: "EPC-01", name: "Precio, moneda y revisión de precios" },
  { id: "EPC-02", name: "Pagos, hitos, retenciones y garantía de cobro" },
  { id: "EPC-03", name: "Garantías y avales" },
  { id: "EPC-04", name: "Inicio, plazos y prórrogas" },
  { id: "EPC-05", name: "Penalizaciones por demora" },
  { id: "EPC-06", name: "Prestaciones garantizadas" },
  { id: "EPC-07", name: "Limitación de responsabilidad" },
  { id: "EPC-08", name: "Indemnidades" },
  { id: "EPC-09", name: "Resolución y cesión" },
  { id: "EPC-10", name: "Suspensión ordenada por el cliente" },
  { id: "EPC-11", name: "Fuerza mayor y eventos imprevisibles" },
  { id: "EPC-12", name: "Modificaciones y reclamaciones" },
  { id: "EPC-13", name: "Alcance, emplazamiento e interfaces" },
  { id: "EPC-14", name: "Pruebas, recepción y transmisión del riesgo" },
  { id: "EPC-15", name: "Periodo de garantía y defectos" },
  { id: "EPC-16", name: "Seguros" },
  { id: "EPC-17", name: "Confidencialidad, propiedad intelectual y software" },
  { id: "EPC-18", name: "Controversias y ley aplicable" },
  { id: "EPC-19", name: "Impuestos, permisos y cambios normativos" },
  { id: "EPC-20", name: "Documentos del contrato y prelación" },
];

export const NO_CONTROL_LABEL = "Sin control asignado";

export function normalizeControlId(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const match = /^EPC-?(\d{1,2})$/i.exec(value.trim());
  if (!match) return null;
  const id = `EPC-${match[1].padStart(2, "0")}`;
  return EPC_CONTROLS.some((control) => control.id === id) ? id : null;
}

export function controlName(id: string | null): string {
  return EPC_CONTROLS.find((control) => control.id === id)?.name ?? NO_CONTROL_LABEL;
}

/** "Plazos y prórrogas (EPC-04)" style label. */
export function controlLabel(id: string | null): string {
  return id ? `${controlName(id)} (${id})` : NO_CONTROL_LABEL;
}
