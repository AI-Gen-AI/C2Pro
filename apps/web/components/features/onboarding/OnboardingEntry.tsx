/**
 * Test Suite ID: S3-11
 * Roadmap Reference: S3-11 Onboarding sample project frontend
 */
"use client";

interface OnboardingEntryProps {
  onStartSampleProject: () => void;
  initialState?: "idle" | "failed";
  errorMessage?: string;
}

export function OnboardingEntry({
  onStartSampleProject,
  initialState = "idle",
  errorMessage,
}: OnboardingEntryProps) {
  const isFailed = initialState === "failed";

  return (
    <section aria-label="Bienvenida" className="space-y-4">
      <h2 className="text-xl font-semibold">Empieza en un minuto</h2>
      <div role="status" className="text-sm text-muted-foreground">
        {isFailed
          ? "No se pudo preparar el espacio de ejemplo"
          : "Listo para abrir un espacio de proyecto de ejemplo"}
      </div>
      <p className="text-sm text-muted-foreground">
        Este camino abre un espacio de ejemplo, sin datos reales, solo para
        evaluar el producto. No crea un proyecto de cliente.
      </p>
      <ul aria-label="Lista de pasos" className="list-disc list-inside text-sm text-muted-foreground text-left max-w-sm mx-auto space-y-1">
        <li>Abrir el espacio del proyecto de ejemplo</li>
        <li>Revisar las alertas de ejemplo</li>
        <li>Consultar las partes interesadas de ejemplo</li>
      </ul>

      <button
        type="button"
        className="inline-flex items-center justify-center rounded-md bg-primary text-primary-foreground font-medium text-sm h-10 px-4 py-2 hover:bg-primary/90 transition-colors"
        onClick={onStartSampleProject}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onStartSampleProject();
          }
        }}
      >
        Empezar con un proyecto de ejemplo
      </button>

      {isFailed ? (
        <div className="mt-4 space-y-2">
          <div role="alert" className="text-sm font-semibold text-destructive">
            {errorMessage ?? "No se pudo preparar el espacio de ejemplo"}
          </div>
          <button
            type="button"
            className="inline-flex items-center justify-center rounded-md border border-input bg-background font-medium text-sm h-10 px-4 py-2 hover:bg-accent hover:text-accent-foreground transition-colors"
            onClick={onStartSampleProject}
          >
            Reintentar
          </button>
        </div>
      ) : null}
    </section>
  );
}
