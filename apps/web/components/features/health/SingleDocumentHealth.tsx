"use client";

/**
 * P0b-L4-5 — the user-visible single-document Health surface.
 *
 * Answers four questions for one uploaded contract: what do I know, what evidence
 * supports it, what is missing, what should I do next. It reads the Health contract
 * published by #581 through the generated client, with the additive risk
 * coverage metadata from #1433.
 *
 * Two product invariants are enforced here, in the render, not merely documented:
 *
 * INV-1 (honest null): a category without qualifying evidence renders
 * "Unknown / Insufficient evidence". It is never 0, never 0%, and never a red zero
 * dressed up as a measured failure — "we did not look" and "we looked and found
 * nothing" are different claims, and neither is a score.
 *
 * INV-COH: Coherence requires enough reconcilable evidence to evaluate consistency.
 * Eligibility is a property of the EVIDENCE, not of the file count -- one document can
 * carry several independently reconcilable claims, and two unrelated documents can
 * carry none. While no subscore has been incorporated this surface shows NO Coherence
 * score and says only that it is unavailable: the contract records whether a subscore
 * was incorporated, not why one was not, so anything more would over-claim.
 *
 * Evidence granularity is disclosed rather than inferred: clause-granular evidence and
 * a degraded whole-document fallback are different product claims, so the surface says
 * which one it is holding and never implies clause-level precision it does not have.
 */

import { AlertTriangle, FileQuestion, FileText, Loader2 } from "lucide-react";
import Link from "next/link";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  CategoryCoverageState,
  CoherenceCategory,
  EvidenceGranularity,
  HealthDimension,
  type CategoryAssessment,
  type FindingSignal,
  type HealthVector,
} from "@/lib/api/generated/models";
import { useGetProjectHealthApiV1ProjectsProjectIdHealthGet } from "@/lib/api/generated/project-health/project-health";
import { RiskCoverageSummary, type HealthVectorWithRiskCoverage } from "./RiskCoverageSummary";
import { HealthB10Dimensions } from "./HealthB10Dimensions";
import { projectHealthB10 } from "./health-b10-adapter";

const CATEGORY_ORDER: CoherenceCategory[] = [
  CoherenceCategory.SCOPE,
  CoherenceCategory.BUDGET,
  CoherenceCategory.TIME,
  CoherenceCategory.TECHNICAL,
  CoherenceCategory.LEGAL,
  CoherenceCategory.QUALITY,
];

/**
 * What a user reads for a category without evidence (Spanish, no internal vocabulary). The
 * reason is deterministic per category: the router found no qualifying clause, which says
 * nothing about the contract being good or bad, so it is never rendered as a score.
 */
const CATEGORY_ES: Record<
  CoherenceCategory,
  { name: string; missing: string; action: string }
> = {
  [CoherenceCategory.SCOPE]: {
    name: "Alcance",
    missing: "alcance de los trabajos y entregables",
    action:
      "Aporte el alcance de los trabajos del contrato para poder evaluar Alcance.",
  },
  [CoherenceCategory.BUDGET]: {
    name: "Presupuesto",
    missing: "precio, forma de pago y facturación",
    action:
      "Aporte las cláusulas de precio y pago del contrato para poder evaluar Presupuesto.",
  },
  [CoherenceCategory.TIME]: {
    name: "Plazo",
    missing: "plazos, hitos y programa",
    action:
      "Aporte las cláusulas de plazo e hitos del contrato para poder evaluar Plazo.",
  },
  [CoherenceCategory.TECHNICAL]: {
    name: "Técnica",
    missing: "especificaciones técnicas y normas aplicables",
    action:
      "Aporte las especificaciones técnicas del contrato para poder evaluar Técnica.",
  },
  [CoherenceCategory.LEGAL]: {
    name: "Legal",
    missing: "responsabilidad, seguros, resolución y ley aplicable",
    action:
      "Aporte las cláusulas de responsabilidad y resolución del contrato para poder evaluar Legal.",
  },
  [CoherenceCategory.QUALITY]: {
    name: "Calidad",
    missing: "plan de calidad, inspección y ensayos",
    action:
      "Aporte el plan de calidad del contrato para poder evaluar Calidad.",
  },
};

const UNAVAILABLE_REASON =
  "no se encontró evidencia suficiente en las cláusulas del documento aprobado";

/** The assessment is computed after approval; poll briefly (~1 min) instead of asking for a reload. */
const POLL_MS = 5_000;
const POLL_MAX_UPDATES = 12;

/** Emitted by the contract scorer only when a coherence subscore was available. */
export const COHERENCE_SUBSCORE_EVIDENCE_REF = "project-coherence-subscore";

/** A category the payload omits is unknown, never quietly absent (INV-1). */
function assessmentFor(
  category: CoherenceCategory,
  assessments: CategoryAssessment[],
): CategoryAssessment {
  return (
    assessments.find((a) => a.category === category) ?? {
      category,
      state: CategoryCoverageState.insufficient_evidence,
    }
  );
}

/**
 * Whether a relational Coherence subscore was actually folded into this vector.
 *
 * ``coherence_subscore`` is deliberately NOT a field on the HealthVector contract — it
 * is an input to the contract scorer, which records the outcome structurally: the
 * ``project-coherence-subscore`` evidence ref is attached to the CONTRACT dimension
 * ONLY when a subscore existed. So this asks for positive evidence rather than
 * inferring from an absent field, which keeps it on the right side of INV-1: no
 * Coherence claim without something backing it.
 */
export function coherenceSubscoreIsIncorporated(
  vector: HealthVector | undefined,
): boolean {
  const contract = vector?.dimensions?.find(
    (signal) => signal.dimension === HealthDimension.contract,
  );
  return (contract?.evidence ?? []).some(
    (ref) => ref.ref_id === COHERENCE_SUBSCORE_EVIDENCE_REF,
  );
}

function statusOf(error: unknown): number | undefined {
  if (typeof error !== "object" || error === null) return undefined;
  const response = (error as { response?: { status?: unknown } }).response;
  return typeof response?.status === "number" ? response.status : undefined;
}

function GranularityDisclosure({
  granularity,
}: {
  granularity?: EvidenceGranularity | null;
}) {
  const text =
    granularity === EvidenceGranularity.clause
      ? "La evidencia es por cláusula: cada referencia apunta a una cláusula concreta del documento."
      : granularity === EvidenceGranularity.document
        ? "La evidencia es del documento completo: no se segmentó en cláusulas, así que las referencias identifican el documento y no una cláusula concreta."
        : "No se informó el nivel de detalle de la evidencia de este análisis.";

  return (
    <p
      data-testid="health-granularity"
      className="text-sm text-muted-foreground"
    >
      {text}
    </p>
  );
}

const EVIDENCE_LINK_CLASS =
  "flex items-center gap-1.5 text-xs text-primary underline transition-colors hover:text-primary/80";
const EVIDENCE_UNAVAILABLE_CLASS =
  "flex items-center gap-1.5 text-xs text-muted-foreground";

/**
 * Health → Evidence. The target document is ONLY the one the assessment names
 * (`single_document_coverage.document_id`); it is never guessed from the project's documents.
 * Clause-level evidence links to the exact clause; anything else links to the document without
 * inventing a clause. Without a named document the evidence is shown as unavailable, not linked.
 */
function EvidenceLinks({
  projectId,
  documentId,
  granularity,
  evidenceIds,
}: {
  projectId: string;
  documentId: string | null;
  granularity?: EvidenceGranularity | null;
  evidenceIds: string[];
}) {
  if (granularity !== EvidenceGranularity.clause) {
    return (
      <div data-testid="health-evidence-links" className="mt-2 space-y-1">
        {documentId ? (
          <Link
            data-testid="health-evidence-link"
            href={`/projects/${projectId}/evidence?documentId=${encodeURIComponent(documentId)}&origin=health`}
            className={EVIDENCE_LINK_CLASS}
          >
            <FileText className="h-3 w-3" aria-hidden="true" />
            Ver la evidencia del documento
          </Link>
        ) : (
          <span className={EVIDENCE_UNAVAILABLE_CLASS}>
            <FileText className="h-3 w-3" aria-hidden="true" />
            Evidencia del documento (no disponible)
          </span>
        )}
      </div>
    );
  }

  return (
    <div data-testid="health-evidence-links" className="mt-2 space-y-1">
      {evidenceIds.map((clauseId, index) =>
        documentId ? (
          <Link
            key={clauseId}
            data-testid="health-evidence-link"
            data-clause-id={clauseId}
            href={`/projects/${projectId}/evidence?documentId=${encodeURIComponent(documentId)}&highlightId=${encodeURIComponent(clauseId)}&origin=health`}
            className={EVIDENCE_LINK_CLASS}
          >
            <FileText className="h-3 w-3" aria-hidden="true" />
            Ver cláusula de apoyo n.º {index + 1}
          </Link>
        ) : (
          <span key={clauseId} className={EVIDENCE_UNAVAILABLE_CLASS}>
            <FileText className="h-3 w-3" aria-hidden="true" />
            Cláusula de apoyo n.º {index + 1} (no disponible)
          </span>
        ),
      )}
    </div>
  );
}

function CategoryTile({
  assessment,
  projectId,
  documentId,
  granularity,
}: {
  assessment: CategoryAssessment;
  projectId: string;
  documentId: string | null;
  granularity?: EvidenceGranularity | null;
}) {
  const isPresent = assessment.state === CategoryCoverageState.present;
  const evidenceIds = assessment.evidence_clause_ids ?? [];
  const text = CATEGORY_ES[assessment.category];
  const findings = assessment.findings ?? [];

  return (
    <div
      data-testid={`health-category-${assessment.category}`}
      className="rounded-lg border bg-card p-4"
    >
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-foreground">
          {assessment.category}{" "}
          <span className="font-normal text-muted-foreground">
            · {text.name}
          </span>
        </h3>
        {/* Textual state, never colour alone (a11y). */}
        <span
          data-testid="health-state"
          className={
            isPresent
              ? "text-xs font-medium text-emerald-700 dark:text-emerald-400"
              : "text-xs font-medium text-amber-700 dark:text-amber-400"
          }
        >
          {isPresent
            ? "Evidencia encontrada"
            : `No disponible: ${UNAVAILABLE_REASON}`}
        </span>
      </div>

      <p className="mt-2 text-xs text-muted-foreground">
        Cláusulas de apoyo:{" "}
        <span
          data-testid="health-evidence-count"
          className="font-mono text-foreground"
        >
          {evidenceIds.length || assessment.evidence_count || 0}
        </span>
      </p>

      {evidenceIds.length > 0 && (
        <EvidenceLinks
          projectId={projectId}
          documentId={documentId}
          granularity={granularity}
          evidenceIds={evidenceIds}
        />
      )}

      {findings.length > 0 && (
        <ul data-testid="health-findings" className="mt-2 space-y-1">
          {findings.map((finding, index) => (
            <li
              key={finding.rule_id ?? index}
              className="text-xs text-foreground"
            >
              {finding.evidence_summary ?? finding.rule_id}
            </li>
          ))}
        </ul>
      )}

      {!isPresent && (
        <p
          data-testid="health-missing-data"
          className="mt-2 text-xs text-muted-foreground"
        >
          Falta: {text.missing}
        </p>
      )}

      {!isPresent && (
        <p
          data-testid="health-gap"
          className="mt-2 rounded-md bg-muted px-2 py-1 text-xs text-foreground"
        >
          {text.action}
        </p>
      )}
    </div>
  );
}

function CrossFindings({ findings }: { findings: FindingSignal[] }) {
  if (findings.length === 0) return null;
  return (
    <div
      data-testid="health-cross-findings"
      className="rounded-lg border bg-card p-4"
    >
      <h3 className="text-sm font-semibold text-foreground">
        Hallazgos entre categorías
      </h3>
      <p className="mt-1 text-xs text-muted-foreground">
        Afectan a dos categorías a la vez, por eso se muestran aparte y no se
        atribuyen a una sola.
      </p>
      <ul className="mt-2 space-y-1">
        {findings.map((finding, index) => (
          <li
            key={finding.rule_id ?? index}
            className="text-xs text-foreground"
          >
            {finding.evidence_summary ?? finding.rule_id}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <Card role="region" aria-label="Salud del documento">
      <CardHeader>
        <CardTitle className="text-sm font-semibold">Salud del documento</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">{children}</CardContent>
    </Card>
  );
}

export function SingleDocumentHealth({ projectId }: { projectId: string }) {
  const { data: response, isLoading, isFetching, isPaused, isError, error } =
    // Health is derived from decisions made elsewhere (an approved revision), so it is revalidated
    // every time the view opens instead of trusting a copy cached for minutes.
    useGetProjectHealthApiV1ProjectsProjectIdHealthGet(projectId, {
      query: {
        refetchOnMount: "always",
        refetchInterval: (query) =>
          query.state.data?.single_document_coverage ||
          query.state.dataUpdateCount >= POLL_MAX_UPDATES
            ? false
            : POLL_MS,
      },
    });

  if (isLoading) {
    return (
      <Shell>
        <p
          data-testid="health-loading"
          className="flex items-center gap-2 text-sm text-muted-foreground"
        >
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
          Cargando la salud del documento…
        </p>
      </Shell>
    );
  }

  if (isError) {
    // A project the caller cannot see is a 404 (#581) and reads differently from a
    // backend failure: one is "not yours / not there", the other is "try again".
    if (statusOf(error) === 404) {
      return (
        <Shell>
          <p
            data-testid="health-not-found"
            className="flex items-center gap-2 text-sm text-muted-foreground"
          >
            <FileQuestion className="h-4 w-4" aria-hidden="true" />
            No se encontró el proyecto, o pertenece a otra organización.
          </p>
        </Shell>
      );
    }
    return (
      <Shell>
        <p
          data-testid="health-error"
          className="flex items-center gap-2 text-sm text-muted-foreground"
        >
          <AlertTriangle className="h-4 w-4" aria-hidden="true" />
          No se pudo cargar la salud del documento. Es un fallo de carga, no un
          hallazgo: no se debe sacar ninguna conclusión de ello.
        </p>
      </Shell>
    );
  }

  const documentHealth = <VerifiedDocumentHealth data={response} projectId={projectId} />;
  const b10 = projectHealthB10(response, projectId);
  if (b10.kind === "absent") return documentHealth;

  return (
    <div className="space-y-5">
      {isFetching || isPaused ? (
        <p role="status" className="text-sm text-muted-foreground">
          {isPaused
            ? "No se han podido actualizar las dimensiones de salud. Comprueba la conexión."
            : "Actualizando las dimensiones de salud…"}
        </p>
      ) : b10.kind === "invalid" ? (
        <p role="alert" className="text-sm text-muted-foreground">
          No se pudieron mostrar las dimensiones de salud. Vuelve a abrir la pestaña para intentarlo de nuevo.
        </p>
      ) : (
        <HealthB10Dimensions dimensions={b10.cards} />
      )}
      {documentHealth}
    </div>
  );
}

function VerifiedDocumentHealth({ data, projectId }: {
  data: HealthVectorWithRiskCoverage | undefined;
  projectId: string;
}) {
  const coverage = data?.single_document_coverage;
  if (!coverage) {
    // Not evaluated is not the same as evaluated-and-empty; say so rather than
    // rendering six confident "unknown" tiles for an analysis that never ran.
    return (
      <Shell>
        <RiskCoverageSummary vector={data} />
        <p
          data-testid="health-unavailable"
          className="text-sm text-muted-foreground"
        >
          No disponible: todavía no hay una evaluación del documento aprobado.
          Se calcula sola al aprobar el documento y aparece aquí en unos
          segundos; si no hay ningún contrato aprobado, suba y apruebe uno para
          ver la cobertura por categoría.
        </p>
      </Shell>
    );
  }

  const assessments = coverage.assessments ?? [];
  const crossFindings = coverage.cross_findings ?? [];
  const sourceDocumentId = coverage.document_id ?? null;

  return (
    <Shell>
      <RiskCoverageSummary vector={data} />
      <GranularityDisclosure
        granularity={data?.single_document_evidence_granularity}
      />

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {CATEGORY_ORDER.map((category) => (
          <CategoryTile
            key={category}
            assessment={assessmentFor(category, assessments)}
            projectId={projectId}
            documentId={sourceDocumentId}
            granularity={data?.single_document_evidence_granularity}
          />
        ))}
      </div>

      <CrossFindings findings={crossFindings} />

      {!coherenceSubscoreIsIncorporated(data) && (
        <p
          data-testid="health-coherence-note"
          className="text-xs text-muted-foreground"
        >
          Coherencia: no disponible para este análisis. Depende de que haya
          evidencia suficiente y conciliable para evaluar la consistencia.
        </p>
      )}
    </Shell>
  );
}
