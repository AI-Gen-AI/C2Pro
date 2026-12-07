import { severityToToken } from "@/lib/ui/severity-tokens";
import type { Gravedad } from "@/lib/pilot-review/findings";

const LEVEL: Record<Gravedad, string> = { CRITICA: "critical", ALTA: "high", MEDIA: "medium", BAJA: "low" };

export function gravedadClass(gravedad: Gravedad | null): string {
  return gravedad ? severityToToken(LEVEL[gravedad]) : severityToToken("none");
}

/** "8 de diciembre de 2026", always Spanish; null for a missing or invalid date. */
export function formatDateEs(value: string | null | undefined): string | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? null
    : date.toLocaleDateString("es-ES", { day: "numeric", month: "long", year: "numeric" });
}

/** "8 dic 2026, 14:05" for a deadline or timestamp. */
export function formatDateTimeEs(value: string | null | undefined): string | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? null
    : date.toLocaleString("es-ES", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
