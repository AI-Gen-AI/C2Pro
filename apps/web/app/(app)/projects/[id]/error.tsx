'use client';

import { useEffect } from 'react';
import { AlertTriangle } from 'lucide-react';
import { Button } from '@/components/ui/button';
import Link from 'next/link';
import { friendlyError } from '@/lib/ui/user-messages';

export default function ProjectError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error('[ProjectError]', error);
  }, [error]);

  return (
    <div className="flex flex-col items-center justify-center py-24 text-center">
      <div className="rounded-full bg-destructive/10 p-4">
        <AlertTriangle className="h-8 w-8 text-destructive" />
      </div>
      <h2 className="mt-4 text-lg font-semibold text-foreground">
        No se pudieron cargar los datos del proyecto
      </h2>
      <p className="mt-2 max-w-md text-sm text-muted-foreground">
        {friendlyError(error, 'Ha ocurrido un error al cargar este proyecto')}
      </p>
      {error.digest ? (
        <p className="mt-1 font-mono text-xs text-muted-foreground">
          Código de error: {error.digest}
        </p>
      ) : null}
      <div className="mt-6 flex gap-3">
        <Button onClick={reset} variant="outline">
          Volver a intentarlo
        </Button>
        <Button asChild variant="ghost">
          <Link href="/projects">Volver a los proyectos</Link>
        </Button>
      </div>
    </div>
  );
}
