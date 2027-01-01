import { useState } from "react";
import { Info } from "lucide-react";
import { badgeVariants } from "@/components/ui/badge";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";

const QUALIFICATION = {
  legacy: {
    label: "Comparación con un método anterior",
    explanation: "Esta comparación se hizo con un método que ya no se usa. Revisa los documentos antes de tomar una decisión.",
  },
  unsupported: {
    label: "Resultado pendiente de validación",
    explanation: "C2Pro no reconoce el método con el que se hizo esta comparación. Comprueba las diferencias en los documentos antes de usar el resultado.",
  },
} as const;

export function ChangeQualification({ status, testId }: { status?: string | null; testId?: string }) {
  const [open, setOpen] = useState(false);
  if (status !== "legacy" && status !== "unsupported") return null;
  const { label, explanation } = QUALIFICATION[status];
  return (
    <TooltipProvider>
      <Tooltip open={open} onOpenChange={setOpen}>
        <TooltipTrigger asChild>
          <button type="button" onClick={(event) => { event.preventDefault(); setOpen(true); }} className={badgeVariants({ variant: "outline", className: "cursor-help whitespace-normal" })} data-testid={testId}>
            <Info aria-hidden="true" className="mr-1 h-3 w-3 shrink-0" />
            {label}
          </button>
        </TooltipTrigger>
        <TooltipContent className="max-w-72">{explanation}</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
