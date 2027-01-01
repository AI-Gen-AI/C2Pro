import type { DashboardSummary } from "@/lib/api/contracts";
import { CoherenceClient } from "@/components/coherence/CoherenceClient";
import { CoherenceNotReadyCard } from "@/components/coherence/CoherenceNotReadyCard";
import { getDashboardSummary } from "@/lib/api/services/dashboard";
import { auth } from "@clerk/nextjs/server";
import Link from "next/link";
import { REQUEST_TIMEOUT_MESSAGE, isRequestTimeoutError } from "@/lib/api/auth-refresh";
import { CoherenceActions } from "./coherence-actions";

export default async function ProjectCoherencePage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams?: Promise<{ cohV1Scenario?: string }>;
}) {
  const { id } = await params;
  const scenario = (await searchParams)?.cohV1Scenario;

  let summary: DashboardSummary | null = null;
  let loadError: string | null = null;
  // No Clerk session/token is a different situation from "the project has no documents yet":
  // the user must sign in again, uploading documents would not help.
  let noSession = false;

  try {
    if (process.env.NODE_ENV !== "production" && scenario) {
      summary = buildCoherenceV1Scenario(id, scenario);
    } else {
      const { getToken } = await auth();
      const token = await getToken();

      if (token) {
        summary = await getDashboardSummary(id, {
          server: true,
          headers: {
            Authorization: `Bearer ${token}`,
          },
        });
      } else {
        noSession = true;
      }
    }
  } catch (error) {
    if ((error as { status?: number } | null)?.status === 401) {
      noSession = true;
    } else {
      // The raw error text is backend/network English: the screen says it in Spanish.
      loadError = isRequestTimeoutError(error)
        ? REQUEST_TIMEOUT_MESSAGE.replace(/\.$/, "")
        : "No se han podido cargar los datos de coherencia ahora mismo";
    }
  }

  return (
    <div className="space-y-5">
      <CoherenceActions projectId={id} />

      {loadError ? (
        <div className="rounded-md border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">
          {loadError}. Comprueba que el servicio esté disponible e inténtalo de nuevo.
        </div>
      ) : null}

      {noSession ? (
        <div
          role="alert"
          data-testid="coherence-no-session"
          className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-warning/30 bg-warning-bg px-4 py-3 text-sm text-warning"
        >
          <span>
            No hemos podido verificar tu sesión, así que no se muestran los datos de
            coherencia. Vuelve a iniciar sesión para verlos.
          </span>
          <Link href="/sign-in" className="font-semibold underline">
            Iniciar sesión
          </Link>
        </div>
      ) : null}

      {!loadError && !noSession && !summary ? <CoherenceNotReadyCard projectId={id} /> : null}

      {summary ? <CoherenceClient summary={summary} /> : null}
    </div>
  );
}

function buildCoherenceV1Scenario(projectId: string, scenario: string): DashboardSummary {
  if (scenario === "contract-only") {
    return {
      project_id: projectId,
      tenant_id: "tenant-demo",
      coherence_score: null,
      global_score: null,
      sub_scores: {},
      weights_used: {},
      alert_count: 1,
      document_count: 1,
      methodology_version: "v1",
      score_version: "coherence-v1",
      score_reason: "insufficient_evidence",
      score_missing_dimensions: ["schedule", "budget"],
      last_updated: "2026-05-01T00:00:00Z",
    };
  }

  return {
    project_id: projectId,
    tenant_id: "tenant-demo",
    coherence_score: 82,
    global_score: 82,
    sub_scores: {
      SCOPE: 84,
      BUDGET: 78,
      QUALITY: 86,
      TECHNICAL: 80,
      LEGAL: 88,
      TIME: 76,
    },
    weights_used: {
      SCOPE: 0.17,
      BUDGET: 0.17,
      QUALITY: 0.16,
      TECHNICAL: 0.16,
      LEGAL: 0.17,
      TIME: 0.17,
    },
    alert_count: 3,
    document_count: 3,
    methodology_version: "v1",
    score_version: "coherence-v1",
    score_reason: null,
    score_missing_dimensions: [],
    last_updated: "2026-05-01T00:00:00Z",
  };
}
