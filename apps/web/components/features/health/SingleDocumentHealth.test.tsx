/**
 * P0b-L4-5 — user-visible single-document Health surface.
 *
 * RED-first acceptance for the twelve required proofs. Every fixture below is built
 * from the GENERATED #581 contract types (HealthVector / SingleDocumentCoverage /
 * CategoryAssessment / EvidenceGranularity), never a hand-rolled parallel shape — if
 * the API contract changes, these fixtures stop compiling rather than drifting.
 */
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders, screen, within } from "@/src/tests/test-utils";
import {
  CategoryCoverageState,
  CoherenceCategory,
  EvidenceGranularity,
  EvidenceTier,
  HealthBand,
  HealthDimension,
  type CategoryAssessment,
  type HealthSignal,
  type SingleDocumentCoverage,
} from "@/lib/api/generated/models";

import {
  COHERENCE_SUBSCORE_EVIDENCE_REF,
  SingleDocumentHealth,
} from "./SingleDocumentHealth";
import type { HealthVectorWithRiskCoverage, RiskCoverage } from "./RiskCoverageSummary";
import { b10 } from "@/src/tests/browser/jv1-health-b10/t3-mixed-example.json";

const healthQueryMock = vi.fn();

vi.mock("@/lib/api/generated/project-health/project-health", () => ({
  useGetProjectHealthApiV1ProjectsProjectIdHealthGet: (...args: unknown[]) =>
    healthQueryMock(...args),
}));

const BUDGET_CLAUSE = "aaaaaaaa-0000-4000-8000-000000000001";
const LEGAL_CLAUSE = "aaaaaaaa-0000-4000-8000-000000000002";

function present(
  category: CoherenceCategory,
  clauseId: string,
): CategoryAssessment {
  return {
    category,
    state: CategoryCoverageState.present,
    evidence_count: 1,
    evidence_clause_ids: [clauseId],
    findings: [],
    missing_data: [],
    gap: null,
  };
}

function insufficient(
  category: CoherenceCategory,
  action: string,
  missing: string[],
): CategoryAssessment {
  return {
    category,
    state: CategoryCoverageState.insufficient_evidence,
    evidence_count: 0,
    evidence_clause_ids: [],
    findings: [],
    missing_data: missing,
    gap: { category, action },
  };
}

const COVERAGE: SingleDocumentCoverage = {
  assessments: [
    insufficient(
      CoherenceCategory.SCOPE,
      "Upload the contract scope / statement of work to assess SCOPE.",
      ["statement of work"],
    ),
    present(CoherenceCategory.BUDGET, BUDGET_CLAUSE),
    insufficient(
      CoherenceCategory.QUALITY,
      "Upload the quality plan / acceptance criteria to assess QUALITY.",
      ["acceptance criteria"],
    ),
    insufficient(
      CoherenceCategory.TECHNICAL,
      "Upload the technical specifications to assess TECHNICAL.",
      ["technical specifications"],
    ),
    present(CoherenceCategory.LEGAL, LEGAL_CLAUSE),
    insufficient(
      CoherenceCategory.TIME,
      "Upload the project schedule to assess TIME.",
      ["project schedule"],
    ),
  ],
  cross_findings: [],
};

/**
 * ``coherence_subscore`` is NOT a HealthVector field — it is an input to the contract
 * scorer, which signals the outcome by attaching the ``project-coherence-subscore``
 * evidence ref to the CONTRACT dimension only when a subscore existed. These fixtures
 * therefore model the real contract, not a convenient invented field.
 */
function contractDimension(withCoherence: boolean): HealthSignal {
  return {
    dimension: HealthDimension.contract,
    band: HealthBand.unknown,
    confidence: 0.5,
    score: null,
    evidence: withCoherence
      ? [
          {
            ref_id: COHERENCE_SUBSCORE_EVIDENCE_REF,
            source: "project_coherence",
            tier: EvidenceTier.weak,
            locator: "overall_score",
          },
        ]
      : [],
    missing_data: withCoherence ? [] : ["coherence subscore unavailable"],
  } as HealthSignal;
}

function vector(overrides: Partial<HealthVectorWithRiskCoverage> = {}): HealthVectorWithRiskCoverage {
  return {
    project_id: "proj-1",
    tenant_id: "tenant-1",
    dimensions: [contractDimension(false)],
    single_document_coverage: COVERAGE,
    single_document_evidence_granularity: EvidenceGranularity.clause,
    ...overrides,
  } as HealthVectorWithRiskCoverage;
}

// The mock can also return malformed B10 payloads to exercise the runtime guard.
function resolved(data: Omit<HealthVectorWithRiskCoverage, "b10"> & { b10?: unknown }) {
  return { data, isLoading: false, isError: false, error: null };
}

function renderHealth() {
  return renderWithProviders(<SingleDocumentHealth projectId="proj-1" />);
}

beforeEach(() => {
  healthQueryMock.mockReset();
});

describe("Dimensiones de Salud B10 en la pestaña", () => {
  const legacy = vector({ risk_coverage: {
    status: "partial", extracted: 3, included: 2, excluded: 1,
    excluded_risks: [{ title: "Garantía de obra", reason: "unverified_quote", document_id: "doc-1", revision_id: "rev-1" }],
  } });
  const panel = () => screen.queryByRole("region", { name: "Dimensiones de salud" });

  it("muestra el resultado añadido y conserva evidencia y riesgos verificados", async () => {
    const data = { ...legacy, b10 };
    healthQueryMock.mockReturnValue(resolved(data));
    renderHealth();
    expect(within(screen.getByRole("region", { name: "Dimensiones de salud" })).getByRole("article", { name: "Entregables" })).toHaveTextContent("Sin puntuación");
    expect(screen.getByRole("region", { name: "Salud del documento" })).toBeVisible();
    await userEvent.click(screen.getByText("Pendientes de verificar"));
    expect(screen.getByText("Garantía de obra")).toBeVisible();
  });

  it.each([undefined, null])("conserva la vista anterior si no hay B10 (%s)", (optionalB10) => {
    const data = { ...legacy, b10: optionalB10 };
    healthQueryMock.mockReturnValue(resolved(data));
    renderHealth();
    expect(panel()).not.toBeInTheDocument();
    expect(screen.getByText("Calculado con 2 de 3 riesgos verificados")).toBeVisible();
  });

  it("presenta un error aislado si B10 es ilegible y no oculta lo verificado", () => {
    const data = { ...legacy, b10: { ...b10, cost: { ...b10.cost, score: null } } };
    healthQueryMock.mockReturnValue(resolved(data));
    renderHealth();
    expect(panel()).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("No se pudieron mostrar las dimensiones de salud");
    expect(screen.getByText("Calculado con 2 de 3 riesgos verificados")).toBeVisible();
  });

  it("no reutiliza una puntuación B10 que se está actualizando", () => {
    const data = { ...legacy, b10 };
    healthQueryMock.mockReturnValue({ ...resolved(data), isFetching: true });
    renderHealth();
    expect(panel()).not.toBeInTheDocument();
    expect(screen.getByText("Actualizando las dimensiones de salud…")).toBeVisible();
    expect(screen.getByText("Calculado con 2 de 3 riesgos verificados")).toBeVisible();
  });

  it("no muestra un B10 anterior si la actualización está en pausa por la conexión", () => {
    const data = { ...legacy, b10 };
    healthQueryMock.mockReturnValue({ ...resolved(data), isPaused: true });
    renderHealth();
    expect(panel()).not.toBeInTheDocument();
    expect(screen.getByText(/Comprueba la conexión/)).toBeVisible();
    expect(screen.getByText("Calculado con 2 de 3 riesgos verificados")).toBeVisible();
  });

  it("dibuja B10 aunque el contrato no tenga cobertura anterior", () => {
    const data = { ...legacy, single_document_coverage: null, b10 };
    healthQueryMock.mockReturnValue(resolved(data));
    renderHealth();
    expect(panel()).toBeVisible();
    expect(screen.getByTestId("health-unavailable")).toBeVisible();
  });
});

describe("Cobertura de riesgos", () => {
  const excludedRisks = [
    { title: "Penalización por demora", reason: "unverified_quote", document_id: "doc-1", revision_id: "rev-1" },
    { title: "Coste de sustitución", reason: "no_anchor", document_id: "doc-1", revision_id: "rev-1" },
    { title: "Ampliación de garantía", reason: "ambiguous_anchor", document_id: "doc-1", revision_id: "rev-1" },
  ] satisfies NonNullable<RiskCoverage["excluded_risks"]>;

  const riskSignal: HealthSignal = {
    dimension: HealthDimension.risk,
    band: HealthBand.healthy,
    score: 87,
    confidence: 0.8,
  };

  function withCoverage(riskCoverage?: RiskCoverage | null) {
    return vector({
      dimensions: [contractDimension(false), riskSignal],
      ...(riskCoverage === undefined ? {} : { risk_coverage: riskCoverage }),
    });
  }

  it("informa de cuántos riesgos se verificaron y muestra la puntuación de ese subconjunto", () => {
    healthQueryMock.mockReturnValue(resolved(withCoverage({
      status: "partial", included: 2, extracted: 5, excluded: 3,
    })));

    renderHealth();

    expect(screen.getByRole("status")).toHaveTextContent("Calculado con 2 de 5 riesgos verificados");
    expect(screen.getByText("Puntuación de riesgo")).toBeVisible();
    expect(screen.getByText("87")).toBeVisible();
  });

  it("muestra la puntuación sin aviso si la cobertura es completa", () => {
    healthQueryMock.mockReturnValue(resolved(withCoverage({
      status: "complete", included: 3, extracted: 3, excluded: 0, excluded_risks: [],
    })));

    renderHealth();

    expect(screen.getByText("87")).toBeVisible();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByText("Pendientes de verificar")).not.toBeInTheDocument();
  });

  it.each([
    ["insufficient", "Cobertura insuficiente: ningún riesgo verificado"],
    ["unknown", "Cobertura desconocida"],
  ] as const)("oculta cualquier puntuación cuando la cobertura es %s", (status, notice) => {
    healthQueryMock.mockReturnValue(resolved(withCoverage({
      status, included: 0, extracted: 3, excluded: 3,
    })));

    renderHealth();

    expect(screen.getByRole("status")).toHaveTextContent(notice);
    expect(screen.queryByText("Puntuación de riesgo")).not.toBeInTheDocument();
    expect(screen.queryByText("87")).not.toBeInTheDocument();
  });

  it("permite desplegar y plegar la lista con cada motivo en español", async () => {
    const user = userEvent.setup();
    healthQueryMock.mockReturnValue(resolved(withCoverage({
      status: "insufficient", included: 0, extracted: 3, excluded: 3, excluded_risks: excludedRisks,
    })));
    renderHealth();

    const summary = screen.getByText("Pendientes de verificar");
    const details = summary.closest("details");
    expect(details).not.toHaveAttribute("open");
    await user.click(summary);
    expect(details).toHaveAttribute("open");
    const items = within(screen.getByRole("list", { name: "Riesgos excluidos" })).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(within(items[0]).getByText("Penalización por demora")).toBeVisible();
    expect(within(items[0]).getByText("cita sin verificar")).toBeVisible();
    expect(within(items[1]).getByText("Coste de sustitución")).toBeVisible();
    expect(within(items[1]).getByText("sin ancla en el contrato")).toBeVisible();
    expect(within(items[2]).getByText("Ampliación de garantía")).toBeVisible();
    expect(within(items[2]).getByText("ancla ambigua")).toBeVisible();
    await user.click(summary);
    expect(details).not.toHaveAttribute("open");
  });

  it.each([undefined, null])("mantiene la vista anterior sin cobertura (%s)", (coverage) => {
    healthQueryMock.mockReturnValue(resolved(withCoverage(coverage)));

    renderHealth();

    expect(screen.getAllByTestId(/^health-category-/)).toHaveLength(6);
    expect(screen.queryByRole("region", { name: "Cobertura de riesgos" })).not.toBeInTheDocument();
    expect(screen.queryByText("87")).not.toBeInTheDocument();
  });

  it("muestra el aviso aun sin evaluación por categoría", () => {
    healthQueryMock.mockReturnValue(resolved({
      ...withCoverage({ status: "unknown", included: 0, extracted: 0, excluded: 0 }),
      single_document_coverage: null,
    }));

    renderHealth();

    expect(screen.getByRole("status")).toHaveTextContent("Cobertura desconocida");
    expect(screen.getByTestId("health-unavailable")).toBeVisible();
  });

  it("no convierte una puntuación nula en cero para una cobertura completa", () => {
    healthQueryMock.mockReturnValue(resolved(vector({
      risk_coverage: { status: "complete", included: 1, extracted: 1, excluded: 0 },
      dimensions: [{ ...riskSignal, score: null }],
    })));

    renderHealth();

    expect(screen.queryByText("Puntuación de riesgo")).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Cobertura de riesgos" })).not.toBeInTheDocument();
  });
});

// ── 1 — six-category view renders from the generated HealthVector type ─────────

describe("Health revalidation", () => {
  it("asks the server again every time the view opens (it is derived from decisions made elsewhere)", () => {
    healthQueryMock.mockReset();
    healthQueryMock.mockReturnValue({
      data: undefined,
      isLoading: true,
      isError: false,
      error: null,
    });
    renderWithProviders(<SingleDocumentHealth projectId="project-1" />);
    expect(healthQueryMock).toHaveBeenCalledWith("project-1", {
      query: expect.objectContaining({ refetchOnMount: "always" }),
    });
  });
});

describe("1 — six-category view from the generated contract", () => {
  it("renders exactly the six canonical categories", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    for (const category of Object.values(CoherenceCategory)) {
      expect(
        screen.getByTestId(`health-category-${category}`),
      ).toBeInTheDocument();
    }
    expect(screen.getAllByTestId(/^health-category-/)).toHaveLength(6);
  });

  it("renders a category the payload omits as insufficient rather than dropping it", () => {
    // A category missing from the payload is NOT evidence of coverage. It must still
    // appear, as unknown — silently rendering five tiles would hide a whole dimension.
    const partial: SingleDocumentCoverage = {
      assessments: COVERAGE.assessments!.filter(
        (a) => a.category !== CoherenceCategory.QUALITY,
      ),
    };
    healthQueryMock.mockReturnValue(
      resolved(vector({ single_document_coverage: partial })),
    );

    renderHealth();

    const quality = screen.getByTestId(
      `health-category-${CoherenceCategory.QUALITY}`,
    );
    expect(
      within(quality).getByText(
        /no disponible: no se encontró evidencia suficiente/i,
      ),
    ).toBeInTheDocument();
  });
});

// ── 2 — PRESENT renders evidence and no gap ───────────────────────────────────

describe("2 — PRESENT category", () => {
  it("shows its evidence count and no missing-evidence gap", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    const budget = screen.getByTestId(
      `health-category-${CoherenceCategory.BUDGET}`,
    );
    expect(
      within(budget).getByTestId("health-evidence-count"),
    ).toHaveTextContent("1");
    expect(within(budget).queryByTestId("health-gap")).not.toBeInTheDocument();
  });
});

// ── 3 — INSUFFICIENT renders Unknown + missing_data + actionable gap ──────────

describe("3 — INSUFFICIENT category", () => {
  it("renders 'Unknown / Insufficient evidence', missing_data and the actionable gap", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    const scope = screen.getByTestId(
      `health-category-${CoherenceCategory.SCOPE}`,
    );
    expect(within(scope).getByTestId("health-state")).toHaveTextContent(
      "No disponible: no se encontró evidencia suficiente en las cláusulas del documento aprobado",
    );
    expect(within(scope).getByTestId("health-missing-data")).toHaveTextContent(
      "alcance de los trabajos",
    );
    expect(within(scope).getByTestId("health-gap")).toHaveTextContent(
      "Aporte el alcance de los trabajos del contrato",
    );
    // Never a number, never internal vocabulary.
    expect(scope.textContent).not.toMatch(
      /\b0\s*%|insufficient_evidence|null/i,
    );
  });
});

// ── 2b — findings render per category, independent of coverage state ─────────

describe("2b — per-category findings", () => {
  it("renders a category's own findings, for PRESENT and INSUFFICIENT alike", () => {
    // findings are independent of coverage state: an issue can exist whether or not
    // the category is evidenced, so both cases must surface them.
    const withFindings: SingleDocumentCoverage = {
      assessments: [
        {
          ...present(CoherenceCategory.BUDGET, BUDGET_CLAUSE),
          findings: [
            {
              rule_id: "BUDGET-UNPRICED-SCOPE",
              clause_id: BUDGET_CLAUSE,
              impact_score: 0.6,
              evidence_summary:
                "Budget omits a priced line for the stated scope.",
            },
          ],
        },
        {
          ...insufficient(
            CoherenceCategory.TIME,
            "Upload the project schedule to assess TIME.",
            ["project schedule"],
          ),
          findings: [
            {
              rule_id: "TIME-NO-MILESTONES",
              clause_id: LEGAL_CLAUSE,
              impact_score: 0.4,
            },
          ],
        },
      ],
    };
    healthQueryMock.mockReturnValue(
      resolved(vector({ single_document_coverage: withFindings })),
    );

    renderHealth();

    const budget = screen.getByTestId(
      `health-category-${CoherenceCategory.BUDGET}`,
    );
    expect(within(budget).getByTestId("health-findings")).toHaveTextContent(
      "Budget omits a priced line for the stated scope.",
    );

    // A finding with no summary still shows something identifiable, never a blank row.
    const time = screen.getByTestId(
      `health-category-${CoherenceCategory.TIME}`,
    );
    expect(within(time).getByTestId("health-findings")).toHaveTextContent(
      "TIME-NO-MILESTONES",
    );
  });

  it("omits the findings list for a category with no findings", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    const budget = screen.getByTestId(
      `health-category-${CoherenceCategory.BUDGET}`,
    );
    expect(
      within(budget).queryByTestId("health-findings"),
    ).not.toBeInTheDocument();
  });
});

// ── 4 — unknown never renders as 0% ───────────────────────────────────────────

describe("4 — honest null", () => {
  it("never renders 0% or a zero score for an unknown category", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    const { container } = renderHealth();

    expect(container.textContent).not.toMatch(/0\s*%/);
    const scope = screen.getByTestId(
      `health-category-${CoherenceCategory.SCOPE}`,
    );
    // The evidence count is a count, not a score, and must not be dressed as one.
    expect(within(scope).queryByRole("progressbar")).not.toBeInTheDocument();
    expect(scope.textContent).not.toMatch(/0\s*%/);
  });

  it("does not render a percentage anywhere on the surface", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    const { container } = renderHealth();

    expect(container.textContent).not.toMatch(/%/);
  });
});

// ── 5 — clause UUID evidence is surfaced traceably ────────────────────────────

describe("5 — evidence traceability", () => {
  // The assessment names its source document (single_document_coverage.document_id). The link
  // targets exactly that document; nothing is inferred from the project's document list.
  const DOCUMENT_B = "bbbbbbbb-0000-4000-8000-00000000000b";

  function attributed(
    granularity: EvidenceGranularity = EvidenceGranularity.clause,
    documentId: string | null = DOCUMENT_B,
  ) {
    return vector({
      single_document_coverage: { ...COVERAGE, document_id: documentId },
      single_document_evidence_granularity: granularity,
    });
  }

  it("links each supporting clause to the Evidence workspace of the assessed document", () => {
    healthQueryMock.mockReturnValue(resolved(attributed()));

    renderHealth();

    const budget = screen.getByTestId(
      `health-category-${CoherenceCategory.BUDGET}`,
    );
    const link = within(
      within(budget).getByTestId("health-evidence-links"),
    ).getByRole("link", {
      name: /ver cláusula de apoyo n.º 1/i,
    });
    expect(link).toHaveAttribute(
      "href",
      `/projects/proj-1/evidence?documentId=${DOCUMENT_B}&highlightId=${BUDGET_CLAUSE}&origin=health`,
    );
    const legal = screen.getByTestId(
      `health-category-${CoherenceCategory.LEGAL}`,
    );
    expect(
      within(legal).getByRole("link", { name: /ver cláusula de apoyo n.º 1/i }),
    ).toHaveAttribute(
      "href",
      `/projects/proj-1/evidence?documentId=${DOCUMENT_B}&highlightId=${LEGAL_CLAUSE}&origin=health`,
    );
  });

  it("uses human-readable labels, not raw clause UUIDs", () => {
    healthQueryMock.mockReturnValue(resolved(attributed()));

    renderHealth();

    const budget = screen.getByTestId(
      `health-category-${CoherenceCategory.BUDGET}`,
    );
    expect(budget).not.toHaveTextContent(BUDGET_CLAUSE);
  });

  it("targets the assessed document even when another contract is listed first in the project", () => {
    healthQueryMock.mockReturnValue(resolved(attributed()));

    renderHealth();

    for (const link of screen.getAllByRole("link", {
      name: /ver cláusula de apoyo/i,
    })) {
      expect(link.getAttribute("href")).toContain(`documentId=${DOCUMENT_B}`);
      expect(link.getAttribute("href")).not.toContain("documentId=aaaaaaaa");
    }
  });

  it("links document-level evidence to the document without fabricating a clause locator", () => {
    healthQueryMock.mockReturnValue(
      resolved(attributed(EvidenceGranularity.document)),
    );

    renderHealth();

    const budget = screen.getByTestId(
      `health-category-${CoherenceCategory.BUDGET}`,
    );
    const links = within(budget).getByTestId("health-evidence-links");
    expect(
      within(links).getByRole("link", { name: /ver la evidencia del documento/i }),
    ).toHaveAttribute(
      "href",
      `/projects/proj-1/evidence?documentId=${DOCUMENT_B}&origin=health`,
    );
    expect(
      within(links).queryByRole("link", { name: /cláusula de apoyo/i }),
    ).not.toBeInTheDocument();
  });

  it("fails closed when the assessment does not name its document: no link, no fallback", () => {
    healthQueryMock.mockReturnValue(
      resolved(attributed(EvidenceGranularity.clause, null)),
    );

    renderHealth();

    const budget = screen.getByTestId(
      `health-category-${CoherenceCategory.BUDGET}`,
    );
    const links = within(budget).getByTestId("health-evidence-links");
    expect(within(links).queryByRole("link")).not.toBeInTheDocument();
    expect(links).toHaveTextContent(/cláusula de apoyo n.º 1 \(no disponible\)/i);
  });

  it("offers no evidence link for a category without evidence", () => {
    healthQueryMock.mockReturnValue(resolved(attributed()));

    renderHealth();

    const scope = screen.getByTestId(
      `health-category-${CoherenceCategory.SCOPE}`,
    );
    expect(
      within(scope).queryByTestId("health-evidence-links"),
    ).not.toBeInTheDocument();
    expect(within(scope).queryByRole("link")).not.toBeInTheDocument();
  });
});

// ── 6 — document granularity is visibly distinguished from clause ────────────

describe("6 — evidence-granularity disclosure", () => {
  it("labels clause granularity as clause-level", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    const disclosure = screen.getByTestId("health-granularity");
    expect(disclosure).toHaveTextContent(/por cláusula/i);
    expect(disclosure).not.toHaveTextContent(/documento completo/i);
  });

  it("discloses document granularity as degraded whole-document evidence", () => {
    healthQueryMock.mockReturnValue(
      resolved(
        vector({
          single_document_evidence_granularity: EvidenceGranularity.document,
        }),
      ),
    );

    renderHealth();

    const disclosure = screen.getByTestId("health-granularity");
    expect(disclosure).toHaveTextContent(/documento completo/i);
    // Must never imply clause-level precision when granularity is document.
    expect(disclosure).not.toHaveTextContent(/por cláusula/i);
  });

  it("does not claim any granularity when the API reports none", () => {
    healthQueryMock.mockReturnValue(
      resolved(vector({ single_document_evidence_granularity: null })),
    );

    renderHealth();

    const disclosure = screen.getByTestId("health-granularity");
    expect(disclosure).not.toHaveTextContent(/por cláusula/i);
    expect(disclosure).not.toHaveTextContent(/documento completo/i);
  });
});

// ── 7 — CROSS findings stay separate ─────────────────────────────────────────

describe("7 — CROSS findings", () => {
  it("renders CROSS findings in their own region, not inside a category", () => {
    healthQueryMock.mockReturnValue(
      resolved(
        vector({
          single_document_coverage: {
            ...COVERAGE,
            cross_findings: [
              {
                rule_id: "CROSS-BUDGET-SCOPE",
                clause_id: `${BUDGET_CLAUSE}|${LEGAL_CLAUSE}`,
                impact_score: 0.7,
                evidence_summary: "Budget line has no matching scope item.",
              },
            ],
          } as SingleDocumentCoverage,
        }),
      ),
    );

    renderHealth();

    const cross = screen.getByTestId("health-cross-findings");
    expect(
      within(cross).getByText(/budget line has no matching scope item/i),
    ).toBeInTheDocument();

    // And it is NOT forced into either of the categories it spans.
    for (const category of Object.values(CoherenceCategory)) {
      const tile = screen.getByTestId(`health-category-${category}`);
      expect(tile.textContent).not.toMatch(
        /budget line has no matching scope item/i,
      );
    }
  });

  it("omits the CROSS region entirely when there are no CROSS findings", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    expect(
      screen.queryByTestId("health-cross-findings"),
    ).not.toBeInTheDocument();
  });
});

// ── 8 — coherence_subscore null suppresses the single-doc Coherence score ─────

describe("8 — Coherence suppression for one document", () => {
  it("shows no Coherence score and explains it in terms of evidence, not file count", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    expect(
      screen.queryByTestId("health-coherence-score"),
    ).not.toBeInTheDocument();
    expect(screen.getByTestId("health-coherence-note")).toHaveTextContent(
      /evidencia\s+suficiente y conciliable/i,
    );
  });

  it("never claims Coherence needs a second document", () => {
    // Document count is not the eligibility predicate: the backend already
    // evaluates cross-clause consistency on clause pairs, so one rich contract
    // can qualify and two unrelated files can fail to.
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    expect(screen.getByTestId("health-coherence-note")).not.toHaveTextContent(
      /al menos dos|segundo documento/i,
    );
  });

  it("does not assert this analysis was judged to have insufficient evidence", () => {
    // Absence of the subscore ref can mean not evaluated, failed, or simply not
    // incorporated. Until the eligibility contract exists, say only "unavailable".
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    expect(screen.getByTestId("health-coherence-note")).not.toHaveTextContent(
      /no ha producido suficiente|evidencia insuficiente/i,
    );
  });

  it("never substitutes zero for an unavailable coherence subscore", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    const note = renderHealth().container.querySelector(
      '[data-testid="health-coherence-note"]',
    );

    expect(note?.textContent).not.toMatch(/\b0\b/);
  });

  it("drops the note once a coherence subscore is actually incorporated", () => {
    // Positive evidence, not an absent field: the CONTRACT dimension carries the
    // project-coherence-subscore evidence ref only when a subscore existed.
    healthQueryMock.mockReturnValue(
      resolved(vector({ dimensions: [contractDimension(true)] })),
    );

    renderHealth();

    expect(
      screen.queryByTestId("health-coherence-note"),
    ).not.toBeInTheDocument();
  });
});

// ── 9 — loading / error / 404 states are explicit ────────────────────────────

describe("9 — loading, error and not-found states", () => {
  it("renders an explicit loading state", () => {
    healthQueryMock.mockReturnValue({
      data: undefined,
      isLoading: true,
      isError: false,
      error: null,
    });

    renderHealth();

    expect(screen.getByTestId("health-loading")).toBeInTheDocument();
    expect(screen.queryByTestId("health-error")).not.toBeInTheDocument();
  });

  it("renders an explicit error state, never an empty success", () => {
    healthQueryMock.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: { response: { status: 500 } },
    });

    renderHealth();

    expect(screen.getByTestId("health-error")).toBeInTheDocument();
    expect(screen.queryAllByTestId(/^health-category-/)).toHaveLength(0);
  });

  it("distinguishes 404 (project not found or not yours) from a generic failure", () => {
    healthQueryMock.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: { response: { status: 404 } },
    });

    renderHealth();

    expect(screen.getByTestId("health-not-found")).toBeInTheDocument();
    expect(screen.queryByTestId("health-error")).not.toBeInTheDocument();
  });

  it("treats an absent assessment as not-yet-evaluated, never as evaluated-empty", () => {
    healthQueryMock.mockReturnValue(
      resolved(
        vector({
          single_document_coverage: null,
          single_document_evidence_granularity: null,
        }),
      ),
    );

    renderHealth();

    expect(screen.getByTestId("health-unavailable")).toHaveTextContent(
      /^No disponible: /,
    );
    expect(screen.queryAllByTestId(/^health-category-/)).toHaveLength(0);
  });

  it("asks the query to keep polling until the assessment arrives, and then stops", () => {
    healthQueryMock.mockReturnValue(
      resolved(
        vector({
          single_document_coverage: null,
          single_document_evidence_granularity: null,
        }),
      ),
    );
    renderHealth();
    const options = healthQueryMock.mock.calls.at(-1)?.[1]?.query
      ?.refetchInterval as (q: unknown) => unknown;
    const pending = {
      state: { data: { single_document_coverage: null }, dataUpdateCount: 1 },
    };
    const done = {
      state: { data: { single_document_coverage: {} }, dataUpdateCount: 1 },
    };
    const exhausted = {
      state: { data: { single_document_coverage: null }, dataUpdateCount: 12 },
    };
    expect(options(pending)).toBe(5000);
    expect(options(done)).toBe(false);
    expect(options(exhausted)).toBe(false);
  });

  it("states every unavailable category in Spanish with a reason, never a number", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));
    renderHealth();
    for (const tile of screen.getAllByTestId("health-state")) {
      if (/Evidencia encontrada/.test(tile.textContent ?? "")) continue;
      expect(tile).toHaveTextContent(/^No disponible: .{10,}/);
      expect(tile.textContent).not.toMatch(/\d/);
    }
  });
});

// ── 10 — the query uses only the generated #581 client ───────────────────────

describe("10 — generated client only", () => {
  it("calls the generated project-health hook with the project id", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    expect(healthQueryMock).toHaveBeenCalled();
    expect(healthQueryMock.mock.calls[0][0]).toBe("proj-1");
  });
});

// ── 12 — accessibility: meaning is not carried by color alone ────────────────

describe("12 — accessibility", () => {
  it("gives every category a textual state, not just a color", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    for (const category of Object.values(CoherenceCategory)) {
      const tile = screen.getByTestId(`health-category-${category}`);
      const state = within(tile).getByTestId("health-state");
      expect(state.textContent?.trim()).not.toHaveLength(0);
    }
  });

  it("exposes the gap as text, so it is not conveyed by an icon or color alone", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    const scope = screen.getByTestId(
      `health-category-${CoherenceCategory.SCOPE}`,
    );
    const gap = within(scope).getByTestId("health-gap");
    expect(gap.textContent?.trim().length).toBeGreaterThan(0);
  });

  it("names the region so assistive tech can reach it", () => {
    healthQueryMock.mockReturnValue(resolved(vector()));

    renderHealth();

    expect(screen.getByRole("region", { name: /salud del documento/i })).toBeInTheDocument();
  });
});
