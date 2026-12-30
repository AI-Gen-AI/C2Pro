import * as React from "react";
import { friendlyError } from "@/lib/ui/user-messages";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export interface RequestErrorProps extends React.HTMLAttributes<HTMLDivElement> {
  /** The failure from the query/request. Timeouts read "El servidor tarda en responder; inténtalo de nuevo." */
  error: unknown;
  /** Spanish sentence for what could not be done, e.g. "No se pudo cargar el listado". */
  fallback: string;
  /** When given, a "Reintentar" action is rendered (typically the query's `refetch`). */
  onRetry?: () => void;
}

/** Inline, Spanish failure notice with a retry action. Raw backend text is never shown. */
export function RequestError({ error, fallback, onRetry, className, ...props }: RequestErrorProps) {
  return (
    <div
      role="alert"
      className={cn(
        "flex flex-wrap items-center justify-between gap-3 rounded-md border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive",
        className,
      )}
      {...props}
    >
      <span>{friendlyError(error, fallback)}</span>
      {onRetry ? (
        <Button type="button" variant="outline" size="sm" onClick={onRetry}>
          Reintentar
        </Button>
      ) : null}
    </div>
  );
}
