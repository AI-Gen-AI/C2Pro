'use client';

interface DemoBannerProps {
  projectName?: string;
  onDismiss?: () => void;
}

export function DemoBanner({
  projectName = "Planta petroquímica EPC",
  onDismiss,
}: DemoBannerProps) {
  return (
    <div
      className="flex w-full items-center justify-center gap-3 border-b border-warning/20 bg-warning-bg px-4 py-2"
      role="status"
      aria-label="Aviso del modo de demostración"
    >
      <span className="rounded-full border border-warning/30 bg-warning/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-[0.2em] text-warning">
        Espacio de demostración
      </span>
      <span className="inline-block h-1.5 w-1.5 rounded-full bg-warning" />
      <span className="text-[11px] font-medium text-warning">
        Solo datos de ejemplo. Estás viendo el proyecto de demostración{" "}
        {projectName}, no el espacio de trabajo de un cliente.
      </span>
      <span className="hidden rounded-full border border-warning/30 bg-warning/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-[0.2em] text-warning md:inline-flex">
        Sin subidas reales
      </span>
      {onDismiss ? (
        <button
          type="button"
          className="text-[11px] font-medium text-warning underline-offset-2 transition hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-warning/60 focus-visible:ring-offset-2 focus-visible:ring-offset-warning-bg"
          onClick={onDismiss}
          aria-label="Cerrar el aviso de demostración"
        >
          Cerrar
        </button>
      ) : null}
    </div>
  );
}
