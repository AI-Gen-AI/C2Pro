"use client";

import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import type { AlertResponse } from "@/lib/api/generated/models";
import {
  buildTriadDiscrepancies,
  type DiscrepancyRow,
} from "@/lib/coherence/triad-discrepancies";

export const NO_DISCREPANCIES_MESSAGE =
  "No se han detectado discrepancias entre los documentos analizados.";

const SEVERITY_VARIANT: Record<
  string,
  "destructive" | "warning" | "secondary" | "outline"
> = {
  critical: "destructive",
  high: "destructive",
  medium: "warning",
  low: "secondary",
};

interface TriadDiscrepanciesProps {
  projectId: string;
  /** `null` while the alert list is loading or failed: an unknown list is never shown as "no discrepancies". */
  alerts: AlertResponse[] | null;
  loading?: boolean;
}

export function TriadDiscrepancies({
  projectId,
  alerts,
  loading = false,
}: TriadDiscrepanciesProps) {
  const rows = alerts ? buildTriadDiscrepancies(alerts, projectId) : [];

  return (
    <section
      className="space-y-3"
      aria-labelledby="triad-discrepancies-heading"
      data-testid="triad-discrepancies"
    >
      <div>
        <h3 id="triad-discrepancies-heading" className="text-lg font-semibold">
          Discrepancias entre documentos
        </h3>
        <p className="mt-1 text-sm text-muted-foreground">
          ¿Qué no cuadra entre el contrato, el presupuesto y el cronograma?
        </p>
      </div>

      {alerts === null ? (
        <p className="rounded-md border border-dashed bg-muted/20 p-4 text-sm text-muted-foreground">
          {loading
            ? "Cargando discrepancias…"
            : "No se han podido cargar las discrepancias. Inténtalo de nuevo."}
        </p>
      ) : rows.length === 0 ? (
        <p
          className="rounded-md border bg-card p-4 text-sm text-muted-foreground"
          data-testid="triad-discrepancies-empty"
        >
          {NO_DISCREPANCIES_MESSAGE}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-md border bg-card shadow-sm">
          <table className="w-full text-left text-sm">
            <thead className="border-b bg-muted/40 text-xs uppercase tracking-wide text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Tipo</th>
                <th className="px-3 py-2 font-medium">Qué dice el contrato</th>
                <th className="px-3 py-2 font-medium">
                  Qué dice el presupuesto o el cronograma
                </th>
                <th className="px-3 py-2 font-medium">Diferencia</th>
                <th className="px-3 py-2 font-medium">Gravedad</th>
                <th className="px-3 py-2 font-medium">Estado</th>
                <th className="px-3 py-2 font-medium">Evidencia</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((row) => (
                <DiscrepancyTableRow key={row.id} row={row} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function DiscrepancyTableRow({ row }: { row: DiscrepancyRow }) {
  return (
    <tr className="align-top" data-testid="triad-discrepancy-row">
      <td className="px-3 py-3 font-medium">{row.kind}</td>
      <td className="px-3 py-3">{row.contractText}</td>
      <td className="px-3 py-3">{row.otherText}</td>
      <td className="px-3 py-3">
        <div className="font-semibold">{row.difference}</div>
        <p className="mt-1 max-w-sm text-xs text-muted-foreground">
          {row.sentence}
        </p>
      </td>
      <td className="px-3 py-3">
        <Badge variant={SEVERITY_VARIANT[row.severityLevel ?? ""] ?? "outline"}>
          {row.severityLabel}
        </Badge>
      </td>
      <td className="px-3 py-3">
        <Badge
          variant={row.provisional ? "warning" : "outline"}
          data-testid="triad-discrepancy-state"
        >
          {row.stateLabel}
        </Badge>
        {row.provisional ? (
          <p className="mt-1 max-w-[180px] text-xs text-muted-foreground">
            Riesgo no confirmado: verificar antes de adjudicar.
          </p>
        ) : null}
      </td>
      <td className="px-3 py-3">
        <ul className="space-y-1">
          {row.contractLink ? (
            <li>
              <Link
                className="text-primary underline-offset-4 hover:underline"
                href={row.contractLink.href}
              >
                {row.contractLink.label}
              </Link>
            </li>
          ) : null}
          {row.excelLinks.map((link) => (
            <li key={link.href}>
              <Link
                className="text-primary underline-offset-4 hover:underline"
                href={link.href}
              >
                {link.label}
              </Link>
            </li>
          ))}
          {!row.contractLink && row.excelLinks.length === 0 ? (
            <li className="text-muted-foreground">—</li>
          ) : null}
        </ul>
      </td>
    </tr>
  );
}
