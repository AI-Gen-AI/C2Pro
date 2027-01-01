/** ADR-034 Enmienda 1: shown on every pilot screen (Resumen, Alertas, Revisión, Evidencia) and in the report note. */
import { AI_ERRORS_NOTICE } from "@/lib/pilot-review/findings";

export function AiNotice({ className }: Readonly<{ className?: string }>) {
  return (
    <p role="note" className={`rounded-md border border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground ${className ?? ""}`}
      data-testid="ai-notice">
      {AI_ERRORS_NOTICE}
    </p>
  );
}
