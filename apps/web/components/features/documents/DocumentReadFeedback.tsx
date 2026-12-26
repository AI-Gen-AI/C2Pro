import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { friendlyError } from '@/lib/ui/user-messages';

type Props =
  | { state: 'loading' }
  | { state: 'error'; error: unknown; hasPreviousList: boolean; retrying: boolean; onRetry: () => void };

export function DocumentReadFeedback(props: Props) {
  if (props.state === 'loading') {
    return (
      <div role="status" className="flex items-center justify-center gap-2 rounded-2xl border bg-card p-8 text-muted-foreground">
        <Loader2 aria-hidden="true" className="h-5 w-5 shrink-0 motion-safe:animate-spin" />
        Cargando documentos...
      </div>
    );
  }

  return (
    <div className="space-y-3 rounded-2xl border border-destructive/30 bg-destructive/5 p-4 text-sm">
      <div role="alert" className="space-y-1">
        <p className="font-medium">{friendlyError(props.error, 'No se pudieron cargar los documentos')}</p>
        {props.hasPreviousList ? <p>Se muestra la última lista disponible. Puede no estar actualizada.</p> : null}
      </div>
      <Button type="button" variant="outline" disabled={props.retrying} onClick={props.onRetry}>
        {props.retrying ? 'Cargando documentos…' : 'Volver a cargar los documentos'}
      </Button>
    </div>
  );
}
