import Link from 'next/link';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { TechnicalDetail } from '@/components/ui/technical-detail';
import { friendlyError } from '@/lib/ui/user-messages';

type Props =
  | { state: 'loading' }
  | { state: 'error'; error: unknown; fetching: boolean; onRetry: () => void }
  | { state: 'empty'; projectId: string; filtered: boolean; onReset: () => void };

export function ReviewQueueFeedback(props: Props) {
  if (props.state === 'loading') {
    return (
      <div role="status" className="flex items-center justify-center py-24 text-muted-foreground" data-testid="review-loading">
        <Loader2 aria-hidden="true" className="mr-2 h-5 w-5 motion-safe:animate-spin" />
        Cargando la cola de revisión...
      </div>
    );
  }

  if (props.state === 'error') {
    return (
      <div className="flex flex-col items-center gap-3 px-4 py-16 text-center" data-testid="review-error" role="alert">
        <p className="text-destructive">{friendlyError(props.error, 'No se pudo cargar la cola de revisión')}</p>
        <Button type="button" variant="outline" disabled={props.fetching} onClick={props.onRetry}>
          {props.fetching ? 'Cargando la revisión…' : 'Volver a cargar la revisión'}
        </Button>
        <TechnicalDetail error={props.error} />
      </div>
    );
  }

  return (
    <div className="space-y-3 rounded-lg border bg-card p-6 text-center text-muted-foreground sm:p-12" data-testid="review-empty">
      {props.filtered ? (
        <>
          <p>No hay elementos con el estado seleccionado.</p>
          <Button type="button" variant="outline" onClick={props.onReset}>Ver todos los estados</Button>
        </>
      ) : (
        <>
          <p>No hay elementos de revisión en este proyecto.</p>
          <p>Consulta en Documentos si el análisis ha terminado o si hay una versión por validar.</p>
          <Button asChild variant="outline"><Link href={`/projects/${props.projectId}/documents`}>Ir a Documentos</Link></Button>
        </>
      )}
    </div>
  );
}
