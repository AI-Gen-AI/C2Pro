/**
 * Test Suite ID: TASK-1347, TASK-OPS-DOCFLOW-010
 * Route Coverage: Project analysis backend summary
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { b1List } from "@/src/tests/fixtures/b1-contract";
import AnalysisPage from "./page";

const getDashboardMock = vi.fn();
const listProjectAlertsMock = vi.fn();
const useProjectDocumentsMock = vi.fn();
const rerunAnalysisMock = vi.fn();
const projectHealthMock = vi.fn();

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "proj-real-7" }),
}));

vi.mock("@/lib/api/generated/coherence-dashboard/coherence-dashboard", () => ({
  useGetCoherenceDashboardApiCoherenceDashboardProjectIdGet: (...args: unknown[]) =>
    getDashboardMock(...args),
}));

vi.mock("@/lib/api/generated/alerts/alerts", () => ({
  useListProjectAlertsApiV1AlertsProjectsProjectIdGet: (...args: unknown[]) =>
    listProjectAlertsMock(...args),
}));

vi.mock("@/lib/api/generated/project-health/project-health", () => ({
  useGetProjectHealthApiV1ProjectsProjectIdHealthGet: (...args: unknown[]) =>
    projectHealthMock(...args),
}));

// Stub only the presentational component; keep the real coherence helper so this page
// test exercises the actual contract logic rather than a convenient double.
vi.mock("@/components/features/health/SingleDocumentHealth", async (importOriginal) => ({
  ...(await importOriginal<
    typeof import("@/components/features/health/SingleDocumentHealth")
  >()),
  SingleDocumentHealth: ({ projectId }: { projectId: string }) => (
    <div data-testid="single-document-health">health for {projectId}</div>
  ),
}));

vi.mock("@/components/features/analysis/AnalysisProgressTracker", () => ({
  AnalysisProgressTracker: ({ projectId }: { projectId: string }) => (
    <div>Lectura de documentos de {projectId}</div>
  ),
}));

vi.mock("@/hooks/useProjectDocuments", () => ({
  useProjectDocuments: (...args: unknown[]) => useProjectDocumentsMock(...args),
}));

vi.mock("@/hooks/useProjectCoherenceActions", () => ({
  useProjectCoherenceActions: () => ({
    rerunAnalysis: rerunAnalysisMock,
    evaluateCoherence: vi.fn(),
    isRerunningAnalysis: false,
    isEvaluating: false,
  }),
}));

describe("Project analysis page real-data boundary", () => {
  beforeEach(() => {
    useProjectDocumentsMock.mockReset();
    rerunAnalysisMock.mockReset();
    projectHealthMock.mockReset();
    projectHealthMock.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: false,
    });
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
  });

  it("renders real backend-shaped coherence metadata and alert payloads", () => {
    getDashboardMock.mockReturnValue({
      data: {
        project_id: "proj-real-7",
        tenant_id: "tenant-1",
        coherence_score: 51,
        global_score: 51,
        sub_scores: { SCOPE: 80, TIME: 51 },
        weights_used: { SCOPE: 0.5, TIME: 0.5 },
        alert_count: 1,
        document_count: 1,
        methodology_version: "3.0",
        score_version: "v1_exponential_decay",
        score_reason: null,
        score_missing_dimensions: ["schedule", "budget"],
        last_updated: "2026-05-07T16:35:41Z",
      },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: {
        items: [
          {
            id: "alert-real-time",
            category: "TIME",
            severity: "medium",
            status: "open",
            message: "Schedule coherence alert from real document",
          },
        ],
      },
      isLoading: false,
      error: null,
    });
    renderWithProviders(<AnalysisPage />);

    expect(screen.getByText(/v1 exponential decay/i)).toBeInTheDocument();
    expect(screen.getByText(/falta evidencia: cronograma, presupuesto/i)).toBeInTheDocument();
    expect(screen.getByText(/schedule coherence alert from real document/i)).toBeInTheDocument();
    expect(screen.getByText(/media/i)).toBeInTheDocument();
  });

  it("renders backend-backed analysis metrics instead of the placeholder card", () => {
    // The Coherence metric now renders only on positive Health evidence that a subscore
    // was incorporated (INV-COH), so this multi-document case must supply it.
    projectHealthMock.mockReturnValue({
      data: {
        project_id: "proj-real-7",
        tenant_id: "tenant-1",
        dimensions: [
          {
            dimension: "contract",
            band: "unknown",
            confidence: 0.5,
            score: null,
            evidence: [
              {
                ref_id: "project-coherence-subscore",
                source: "project_coherence",
                tier: "weak",
                locator: "overall_score",
              },
            ],
            missing_data: [],
          },
        ],
      },
      isLoading: false,
      isError: false,
    });
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: 84,
        sub_scores: { BUDGET: 59 },
        alert_count: 3,
        document_count: 9,
      },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: {
        items: [
          {
            id: "alert-1",
            severity: "critical",
            status: "open",
            message: "Date mismatch",
          },
          {
            id: "alert-2",
            severity: "high",
            status: "open",
            message: "Budget drift",
          },
          {
            id: "alert-3",
            severity: "low",
            status: "resolved",
            message: "Closed signal",
          },
        ],
      },
      isLoading: false,
      error: null,
    });
    renderWithProviders(<AnalysisPage />);

    expect(getDashboardMock).toHaveBeenCalledWith("proj-real-7");
    expect(listProjectAlertsMock).toHaveBeenCalledWith("proj-real-7", undefined);
    expect(screen.getByText(/resumen del análisis/i)).toBeInTheDocument();
    expect(screen.getAllByText("84").length).toBeGreaterThan(0);
    expect(screen.getAllByText("2").length).toBeGreaterThan(0);
    expect(screen.getAllByText("9").length).toBeGreaterThan(0);
    expect(screen.getByText("Coherencia del presupuesto")).toBeInTheDocument();
    expect(screen.getByText("59")).toBeInTheDocument();
    expect(screen.queryByText("41%")).not.toBeInTheDocument();
    expect(screen.getByText(/date mismatch/i)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /open processing stream/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /process\/stream/i })).not.toBeInTheDocument();
    expect(screen.getByText(/lectura de documentos/i)).toBeInTheDocument();
    expect(
      screen.queryByText(/centro de alertas, riesgos y hallazgos automatizados/i),
    ).not.toBeInTheDocument();
  });

  it("renders an honest budget coherence placeholder when budget evidence is missing", () => {
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: 84,
        sub_scores: { SCOPE: 80 },
        alert_count: 0,
        document_count: 2,
      },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: { items: [] },
      isLoading: false,
      error: null,
    });
    renderWithProviders(<AnalysisPage />);

    expect(screen.getByText("Coherencia del presupuesto")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
    expect(screen.getByTitle("Requiere un documento de presupuesto")).toBeInTheDocument();
    expect(screen.queryByText("Budget Pressure")).not.toBeInTheDocument();
  });

  it("disables re-run analysis until the triplet is complete", () => {
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: 84,
        sub_scores: { BUDGET: 59 },
        alert_count: 0,
        document_count: 1,
      },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: { items: [] },
      isLoading: false,
      error: null,
    });
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "contract",
          name: "Contract.pdf",
          type: "contract",
          status: "parsed",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    renderWithProviders(<AnalysisPage />);

    expect(screen.getByRole("button", { name: /repetir análisis/i })).toBeDisabled();
    expect(screen.getByText(/sube el contrato, el presupuesto y el cronograma/i)).toBeInTheDocument();
  });
});

describe("P0b-L4-5 — Health surface placement and Coherence suppression", () => {
  // Models the real contract: coherence_subscore is not a HealthVector field; the
  // CONTRACT dimension carries the project-coherence-subscore evidence ref only when a
  // subscore was actually incorporated.
  function vectorWithCoherence(incorporated: boolean) {
    return {
      project_id: "proj-real-7",
      tenant_id: "tenant-1",
      dimensions: [
        {
          dimension: "contract",
          band: "unknown",
          confidence: 0.5,
          score: null,
          evidence: incorporated
            ? [
                {
                  ref_id: "project-coherence-subscore",
                  source: "project_coherence",
                  tier: "weak",
                  locator: "overall_score",
                },
              ]
            : [],
          missing_data: incorporated ? [] : ["coherence subscore unavailable"],
        },
      ],
    };
  }

  function baseMocks() {
    getDashboardMock.mockReturnValue({
      data: { coherence_score: 62, score_version: "v1_weighted" },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: { items: [] },
      isLoading: false,
      error: null,
    });
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        { id: "contract", name: "Contract.pdf", type: "contract", status: "parsed" },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
  }

  it("mounts the single-document Health surface for this project", () => {
    baseMocks();
    projectHealthMock.mockReturnValue({
      data: vectorWithCoherence(false),
      isLoading: false,
      isError: false,
    });

    renderWithProviders(<AnalysisPage />);

    expect(screen.getByTestId("single-document-health")).toHaveTextContent(
      "proj-real-7",
    );
  });

  function expectNoCoherenceNumber() {
    // Neither readout may show a number, and neither may substitute zero.
    expect(screen.queryByTestId("analysis-coherence-score")).not.toBeInTheDocument();
    expect(screen.queryByText("Índice de coherencia")).not.toBeInTheDocument();
    const note = screen.getByTestId("analysis-coherence-unavailable");
    expect(note.textContent).not.toMatch(/\b0\b/);
    expect(note.textContent).not.toMatch(/\b62\b/);
    return note;
  }

  it("1 — while Health is loading, shows no Coherence number", () => {
    // Not-yet-known is not permission to show the legacy dashboard number.
    baseMocks();
    projectHealthMock.mockReturnValue({
      data: undefined,
      isLoading: true,
      isError: false,
    });

    renderWithProviders(<AnalysisPage />);

    expect(expectNoCoherenceNumber()).toHaveAttribute("data-reason", "loading");
  });

  it("2 — when the Health request errors, shows no Coherence number", () => {
    // And does NOT infer "single document" from a failed request: that would turn an
    // infrastructure failure into a product finding.
    baseMocks();
    projectHealthMock.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: { response: { status: 500 } },
    });

    renderWithProviders(<AnalysisPage />);

    const note = expectNoCoherenceNumber();
    expect(note).toHaveAttribute("data-reason", "unverified");
    expect(note).not.toHaveTextContent(/al menos\s+dos/i);
  });

  it("3 — loaded with no subscore evidence, reports availability neutrally", () => {
    // Only a LOADED vector lacking the evidence licenses the single-document claim.
    baseMocks();
    projectHealthMock.mockReturnValue({
      data: vectorWithCoherence(false),
      isLoading: false,
      isError: false,
    });

    renderWithProviders(<AnalysisPage />);

    const note = expectNoCoherenceNumber();
    expect(note).toHaveAttribute("data-reason", "coherence_unavailable");
    expect(note).toHaveTextContent(/aún no está disponible para este análisis/i);
    expect(note).toHaveTextContent(/evidencia suficiente/i);
    // Document count is not the eligibility predicate.
    expect(note).not.toHaveTextContent(/al menos\s+dos|segundo documento/i);
    // The contract records whether a subscore was incorporated, not why it was
    // not, so the copy must not pass judgement on THIS analysis.
    expect(note).not.toHaveTextContent(/no ha producido suficiente|evidencia insuficiente/i);
  });

  it.each([
    ["insufficient_active_weight", "insufficient_evidence", /no basta para calcular un índice/i],
    ["contract_rejected", "contract_rejected", /se rechazó el contrato/i],
    ["not_evaluated", "not_evaluated", /aún no se ha evaluado/i],
  ])("S3 — the persisted reason %s is told apart and never becomes a number", (reason, expected, copy) => {
    baseMocks();
    getDashboardMock.mockReturnValue({
      data: { coherence_score: null, score_reason: reason, sub_scores: {}, document_count: 1 },
      isLoading: false,
      error: null,
    });
    projectHealthMock.mockReturnValue({ data: vectorWithCoherence(true), isLoading: false, isError: false });

    renderWithProviders(<AnalysisPage />);

    const note = expectNoCoherenceNumber();
    expect(note).toHaveAttribute("data-reason", expected);
    expect(note).toHaveTextContent(copy as RegExp);
    expect(note).not.toHaveTextContent(/contrato pendiente de aprobación/i);
  });

  it("S3 — a pending contract has null Score, no budget subscore and a real review route", () => {
    baseMocks();
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: null,
        score_reason: "contract_pending_approval",
        sub_scores: { BUDGET: 87 },
        document_count: 1,
      },
      isLoading: false,
      error: null,
    });
    projectHealthMock.mockReturnValue({
      data: vectorWithCoherence(true),
      isLoading: false,
      isError: false,
    });

    renderWithProviders(<AnalysisPage />);

    const note = expectNoCoherenceNumber();
    expect(note).toHaveAttribute("data-reason", "contract_pending_approval");
    expect(note).toHaveTextContent(/contrato pendiente de aprobación/i);
    expect(note).toHaveTextContent(/no habrá índice/i);
    expect(screen.getByTestId("analysis-review-contract-link")).toHaveAttribute(
      "href",
      "/projects/proj-real-7/review",
    );
    expect(screen.getByTitle("A la espera de la aprobación del contrato para evaluar la coherencia"))
      .toHaveTextContent("—");
    expect(screen.queryByText("87")).not.toBeInTheDocument();
  });

  it("B1 — a selective-review contract says 'Análisis completado · N decisiones pendientes', never 'pendiente de aprobación'", () => {
    baseMocks();
    listProjectAlertsMock.mockReturnValue({ data: b1List(5), isLoading: false, error: null });
    getDashboardMock.mockReturnValue({
      data: { coherence_score: null, score_reason: "contract_pending_approval", sub_scores: {}, document_count: 1 },
      isLoading: false,
      error: null,
    });
    projectHealthMock.mockReturnValue({ data: vectorWithCoherence(true), isLoading: false, isError: false });

    renderWithProviders(<AnalysisPage />);

    const note = expectNoCoherenceNumber();
    expect(note).toHaveTextContent(/análisis completado · \d+ decisiones? pendientes?/i);
    expect(note).toHaveTextContent(/presupuesto y el cronograma/i);
    expect(note).not.toHaveTextContent(/pendiente de aprobación/i);
    expect(screen.queryByTitle(/aprobación del contrato/i)).not.toBeInTheDocument();
  });

  it("S3 — a stale numeric dashboard cannot override an explicit pending-approval reason", () => {
    baseMocks();
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: 91,
        score_reason: "contract_pending_approval",
        sub_scores: { BUDGET: 79 },
        document_count: 3,
      },
      isLoading: false,
      error: null,
    });
    projectHealthMock.mockReturnValue({
      data: vectorWithCoherence(true),
      isLoading: false,
      isError: false,
    });

    renderWithProviders(<AnalysisPage />);

    expect(expectNoCoherenceNumber()).toHaveAttribute("data-reason", "contract_pending_approval");
    expect(screen.queryByText("91")).not.toBeInTheDocument();
    expect(screen.queryByText("79")).not.toBeInTheDocument();
  });

  it("S3 — a backend null remains unavailable even if Health still has an older subscore ref", () => {
    baseMocks();
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: null,
        score_reason: null,
        sub_scores: {},
        document_count: 1,
      },
      isLoading: false,
      error: null,
    });
    projectHealthMock.mockReturnValue({
      data: vectorWithCoherence(true),
      isLoading: false,
      isError: false,
    });

    renderWithProviders(<AnalysisPage />);

    expect(expectNoCoherenceNumber()).toHaveAttribute("data-reason", "coherence_unavailable");
    expect(screen.queryByTestId("analysis-review-contract-link")).not.toBeInTheDocument();
  });

  it("S3 — a genuine numeric zero with positive trusted evidence is a valid Score", () => {
    baseMocks();
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: 0,
        score_reason: null,
        sub_scores: {},
        document_count: 3,
      },
      isLoading: false,
      error: null,
    });
    projectHealthMock.mockReturnValue({
      data: vectorWithCoherence(true),
      isLoading: false,
      isError: false,
    });

    renderWithProviders(<AnalysisPage />);

    expect(screen.getByTestId("analysis-coherence-score")).toHaveTextContent("0");
    expect(screen.queryByTestId("analysis-coherence-unavailable")).not.toBeInTheDocument();
  });

  it("4 — with positive subscore evidence, renders the Coherence readouts unchanged", () => {
    baseMocks();
    projectHealthMock.mockReturnValue({
      data: vectorWithCoherence(true),
      isLoading: false,
      isError: false,
    });

    renderWithProviders(<AnalysisPage />);

    expect(screen.getByTestId("analysis-coherence-score")).toHaveTextContent("62");
    expect(screen.getByText("Índice de coherencia")).toBeInTheDocument();
    expect(
      screen.queryByTestId("analysis-coherence-unavailable"),
    ).not.toBeInTheDocument();
  });
});
