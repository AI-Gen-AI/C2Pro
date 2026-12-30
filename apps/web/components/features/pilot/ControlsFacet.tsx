"use client";

/**
 * "Controles EPC": the 20 contract controls as a collapsible facet of the risk register. Each control shows its state
 * and finding count; clicking one filters the register by that control. States use the buyer's words, each with a
 * one-line tooltip. No state means the contract is approved.
 */
import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { controlName } from "@/lib/pilot-review/epc-controls";
import type { ControlRow, ControlStatus } from "@/lib/pilot-review/findings";

export const CONTROL_STATE_FACET: Record<ControlStatus, { label: string; tooltip: string }> = {
  CON_RIESGO: { label: "Con riesgo", tooltip: "La IA ha señalado al menos un riesgo en este control." },
  AUSENTE: { label: "Ausente en el contrato", tooltip: "La IA no ha encontrado en el contrato un elemento que se espera en este control." },
  CUBIERTO: { label: "Tratado sin riesgos detectados", tooltip: "El contrato trata este control y la IA no ha detectado riesgos. No equivale a aprobarlo." },
  NO_EVALUADO: { label: "Sin conclusión del análisis", tooltip: "La IA no ha podido concluir sobre este control; revísalo tú." },
};

const VARIANT: Record<ControlStatus, "success" | "warning" | "destructive" | "outline"> = {
  CUBIERTO: "success",
  CON_RIESGO: "warning",
  AUSENTE: "destructive",
  NO_EVALUADO: "outline",
};

export function ControlsFacet({
  controls,
  selected,
  onSelect,
}: Readonly<{ controls: readonly ControlRow[]; selected: string | null; onSelect: (controlId: string | null) => void }>) {
  const [open, setOpen] = useState(true);
  return (
    <section id="controles-epc" aria-label="Controles EPC" className="rounded-lg border bg-card" data-testid="controls-facet">
      <button type="button" className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm font-semibold"
        aria-expanded={open} onClick={() => setOpen((current) => !current)} data-testid="controls-facet-toggle">
        {open ? <ChevronDown className="h-4 w-4" aria-hidden /> : <ChevronRight className="h-4 w-4" aria-hidden />}
        Controles EPC
        {selected ? <span className="ml-2 text-xs font-normal text-muted-foreground">Filtrando por {selected}</span> : null}
      </button>
      {open ? (
        <ul className="divide-y border-t">
          {controls.map((row) => {
            const state = CONTROL_STATE_FACET[row.status];
            const active = selected === row.controlId;
            return (
              <li key={row.controlId}>
                <button type="button" aria-pressed={active}
                  className={`flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-muted/50 ${active ? "bg-primary/10" : ""}`}
                  onClick={() => onSelect(active ? null : row.controlId)}
                  data-testid={`facet-control-${row.controlId}`}>
                  <span className="min-w-0 flex-1 truncate">
                    <span className="font-mono text-xs">{row.controlId}</span> · {controlName(row.controlId)}
                  </span>
                  <Badge variant={VARIANT[row.status]} title={state.tooltip} className="whitespace-normal text-xs"
                    data-testid={`facet-state-${row.controlId}`}>
                    {state.label}
                  </Badge>
                  <span className="w-6 text-right font-mono text-xs" aria-label={`${row.count} hallazgos`}>{row.count}</span>
                </button>
              </li>
            );
          })}
        </ul>
      ) : null}
    </section>
  );
}
