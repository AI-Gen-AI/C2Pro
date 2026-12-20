import { ChevronDown, CircleAlert } from "lucide-react";
import { HealthDimension, type HealthVector } from "@/lib/api/generated/models";

type ExcludedRisk = {
  title: string;
  reason: "unverified_quote" | "no_anchor" | "ambiguous_anchor";
  document_id: string;
  revision_id: string;
};

// Additive wire fields from #1433. Keep this local until the generated API
// types include all four states; the request still uses the generated client.
export type RiskCoverage = {
  status: "complete" | "partial" | "insufficient" | "unknown";
  extracted: number;
  included: number;
  excluded: number;
  excluded_risks?: ExcludedRisk[];
};

export type HealthVectorWithRiskCoverage = HealthVector & {
  risk_coverage?: RiskCoverage | null;
};

function coverageNotice(coverage: RiskCoverage) {
  switch (coverage.status) {
    case "complete":
      return null;
    case "partial":
      return `Calculado con ${coverage.included} de ${coverage.extracted} riesgos verificados`;
    case "insufficient":
      return "Cobertura insuficiente: ningún riesgo verificado";
    default:
      return "Cobertura desconocida";
  }
}

function reasonLabel(reason: ExcludedRisk["reason"]) {
  switch (reason) {
    case "unverified_quote":
      return "cita sin verificar";
    case "no_anchor":
      return "sin ancla en el contrato";
    case "ambiguous_anchor":
      return "ancla ambigua";
    default:
      return "motivo no disponible";
  }
}

export function RiskCoverageSummary({
  vector,
}: {
  vector: HealthVectorWithRiskCoverage | undefined;
}) {
  const coverage = vector?.risk_coverage;
  if (!coverage) return null;

  // Only an explicit scoreable state can reveal the score. Never fall back to
  // the composite or show a stale numeric risk result in a closed state.
  const score =
    coverage.status === "complete" || coverage.status === "partial"
      ? vector.dimensions.find(
          ({ dimension }) => dimension === HealthDimension.risk,
        )?.score
      : null;
  const hasScore = typeof score === "number" && Number.isFinite(score);
  const notice = coverageNotice(coverage);
  const excludedRisks = coverage.excluded_risks ?? [];
  if (!notice && !hasScore && excludedRisks.length === 0) return null;

  return (
    <section
      aria-label="Cobertura de riesgos"
      className="space-y-3 rounded-lg border p-3 sm:p-4"
    >
      {notice && (
        <p
          role="status"
          className="flex items-start gap-2 rounded-md border border-warning/25 bg-warning-bg px-3 py-2.5 text-sm font-medium text-foreground"
        >
          <CircleAlert
            aria-hidden="true"
            className="mt-0.5 size-4 shrink-0 text-warning"
          />
          {notice}
        </p>
      )}
      {hasScore && (
        <dl className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-1">
          <dt className="text-sm font-medium">Puntuación de riesgo</dt>
          <dd className="font-mono text-xl font-semibold tabular-nums">
            {score.toLocaleString("es-ES")}
          </dd>
        </dl>
      )}
      {excludedRisks.length > 0 && (
        <details className="group rounded-md border bg-muted/35">
          <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-2 rounded-md px-3 py-2 text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden">
            Pendientes de verificar
            <ChevronDown
              aria-hidden="true"
              className="size-4 shrink-0 text-muted-foreground group-open:rotate-180"
            />
          </summary>
          <ul aria-label="Riesgos excluidos" className="divide-y border-t px-3">
            {excludedRisks.map((risk, index) => (
              <li
                key={`${risk.document_id}:${risk.revision_id}:${index}`}
                className="space-y-0.5 py-2.5 text-sm wrap-anywhere"
              >
                <p className="font-medium">{risk.title}</p>
                <p className="text-muted-foreground">
                  {reasonLabel(risk.reason)}
                </p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
