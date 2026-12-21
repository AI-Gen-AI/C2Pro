/** Test Suite ID: TS-WEB-JV1-T4-HEALTH. Not an application route. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createRoot } from "react-dom/client";

import "@fontsource-variable/inter";
import "@/app/globals.css";
import { HealthB10Dimensions } from "@/components/features/health/HealthB10Dimensions";
import { SingleDocumentHealth } from "@/components/features/health/SingleDocumentHealth";
import { useGetProjectHealthApiV1ProjectsProjectIdHealthGet } from "@/lib/api/generated/project-health/project-health";
import { setupWorker } from "@/mocks/msw-browser";
import { fixtureCards, healthHandler, projectId } from "./mock-health";

function Preview() {
  const { data, isError } =
    useGetProjectHealthApiV1ProjectsProjectIdHealthGet(projectId);
  const dimensions = fixtureCards(data);
  return (
    <main className="mx-auto max-w-7xl space-y-5 p-4 sm:p-8">
      <header className="space-y-1 border-b pb-4">
        <p className="text-xs font-medium text-muted-foreground">
          Proyecto sintético · Vista de pruebas
        </p>
        <h1 className="text-2xl font-semibold tracking-tight">Salud</h1>
      </header>
      {dimensions ? (
        <HealthB10Dimensions dimensions={dimensions} />
      ) : (
        <p role={isError ? "alert" : "status"}>
          {isError
            ? "No se pudo cargar la vista de pruebas."
            : "Cargando la vista de pruebas…"}
        </p>
      )}
      <SingleDocumentHealth projectId={projectId} />
    </main>
  );
}

const container = document.getElementById("root");
if (!container) throw new Error("Missing Health fixture mount");
const root = createRoot(container);
const worker = setupWorker(
  healthHandler(new URLSearchParams(location.search).has("sin-cronograma")),
);
void worker.start({ onUnhandledRequest: "error", quiet: true }).then(() => {
  root.render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <Preview />
    </QueryClientProvider>,
  );
});
