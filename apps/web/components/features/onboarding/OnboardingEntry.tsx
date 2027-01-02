/**
 * Test Suite ID: JAN-FS-04 (antes S3-11)
 * Roadmap Reference: primera sesión guiada del comprador (criterio de enero).
 *
 * La primera pantalla de un comprador que acaba de entrar y todavía no tiene ningún proyecto.
 * Ofrece su camino como acción principal —crear su proyecto con sus tres documentos— y deja el
 * proyecto de ejemplo como alternativa para ver el producto lleno. Antes solo existía el ejemplo:
 * quien traía su contrato tenía que descartar la bienvenida para encontrar «Crear proyecto».
 */
"use client";

interface OnboardingEntryProps {
  onStartSampleProject: () => void;
  /** El camino del comprador: su propio proyecto. Sin esto solo queda el ejemplo. */
  onCreateProject?: () => void;
  initialState?: "idle" | "failed";
  errorMessage?: string;
}

const WHAT_YOU_NEED = [
  {
    name: "Contrato",
    detail: "PDF o Word. De aquí salen los plazos y las obligaciones que se vigilan.",
  },
  {
    name: "Cronograma",
    detail: "Excel. Las fechas de la obra y sus hitos.",
  },
  {
    name: "Presupuesto",
    detail: "Excel. Las partidas contratadas y el coste previsto.",
  },
];

export function OnboardingEntry({
  onStartSampleProject,
  onCreateProject,
  initialState = "idle",
  errorMessage,
}: OnboardingEntryProps) {
  const isFailed = initialState === "failed";

  return (
    <section aria-label="Bienvenida" className="space-y-5 text-left">
      <div className="space-y-2">
        <h2 className="text-2xl font-semibold">Empieza con tu proyecto</h2>
        <p className="text-sm text-muted-foreground">
          Sube el contrato, el cronograma y el presupuesto. C2Pro los cruza y te dice qué plazo
          vence, qué está en riesgo y qué hay que comprar.
        </p>
      </div>

      <ul aria-label="Lo que necesitas" className="space-y-2">
        {WHAT_YOU_NEED.map((item) => (
          <li key={item.name} className="space-y-0.5 text-sm">
            <span className="block font-medium">{item.name}</span>
            <span className="block text-muted-foreground">{item.detail}</span>
          </li>
        ))}
      </ul>

      {onCreateProject ? (
        <div className="space-y-2">
          <button
            type="button"
            data-testid="first-session-create-project"
            className="inline-flex min-h-11 w-full items-center justify-center rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition-colors hover:bg-primary/90 sm:w-auto"
            onClick={onCreateProject}
          >
            Crear mi proyecto
          </button>
          <p className="text-xs text-muted-foreground">
            Se tarda unos minutos. Puedes empezar solo con el contrato y subir el resto después.
          </p>
        </div>
      ) : null}

      {/* Con el ejemplo fallido, su reintento ocupa este sitio: dos botones para lo mismo sobran. */}
      {isFailed ? null : (
        <div className="space-y-2 border-t border-border/60 pt-4">
          <p className="text-sm font-medium">¿Prefieres verlo primero con datos de ejemplo?</p>
          <button
            type="button"
            data-testid="first-session-sample-project"
            className="inline-flex min-h-11 w-full items-center justify-center rounded-md border border-input bg-background px-4 py-2 text-sm font-medium transition-colors hover:bg-accent hover:text-accent-foreground sm:w-auto"
            onClick={onStartSampleProject}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                onStartSampleProject();
              }
            }}
          >
            Ver un proyecto de ejemplo
          </button>
          <p role="status" className="text-xs text-muted-foreground">
            El ejemplo no lleva tus datos y no crea un proyecto de cliente.
          </p>
        </div>
      )}

      {isFailed ? (
        <div className="space-y-2">
          <div role="alert" className="text-sm font-semibold text-destructive">
            {errorMessage ?? "No se pudo preparar el proyecto de ejemplo"}
          </div>
          <button
            type="button"
            className="inline-flex min-h-11 items-center justify-center rounded-md border border-input bg-background px-4 py-2 text-sm font-medium transition-colors hover:bg-accent hover:text-accent-foreground"
            onClick={onStartSampleProject}
          >
            Reintentar
          </button>
        </div>
      ) : null}
    </section>
  );
}
