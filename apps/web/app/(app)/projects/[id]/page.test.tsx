/**
 * Test Suite ID: TASK-1347
 * Route Coverage: Project overview detail page uses generated backend queries
 */
import { cleanup } from "@testing-library/react";
import { englishFindings } from "@/src/tests/english-sweep";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders, screen } from "@/src/tests/test-utils";

const getDashboardMock = vi.fn();
const listProjectAlertsMock = vi.fn();
const useProjectMock = vi.fn();
const useProjectDocumentsMock = vi.fn();

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "proj_real_001" }),
}));

vi.mock("@/lib/api/generated/coherence-dashboard/coherence-dashboard", () => ({
  useGetCoherenceDashboardApiCoherenceDashboardProjectIdGet: (...args: unknown[]) =>
    getDashboardMock(...args),
}));

vi.mock("@/lib/api/generated/alerts/alerts", () => ({
  useListProjectAlertsApiV1AlertsProjectsProjectIdGet: (...args: unknown[]) =>
    listProjectAlertsMock(...args),
}));

vi.mock("@/hooks/useProject", () => ({
  useProject: (...args: unknown[]) => useProjectMock(...args),
}));

const usePilotFindingsMock = vi.fn();
vi.mock("@/lib/pilot-review/use-pilot-findings", () => ({
  usePilotFindings: (...args: unknown[]) => usePilotFindingsMock(...args),
}));

const useSelectiveRunMock = vi.fn();
vi.mock("@/lib/pilot-review/use-selective-run", () => ({
  useSelectiveRun: (...args: unknown[]) => useSelectiveRunMock(...args),
}));

vi.mock("@/hooks/useProjectDocuments", () => ({
  useProjectDocuments: (...args: unknown[]) => useProjectDocumentsMock(...args),
}));

import ProjectOverviewPage from "./page";

afterEach(cleanup);

describe("ProjectOverviewPage", () => {
  beforeEach(() => {
    useSelectiveRunMock.mockReset();
    useSelectiveRunMock.mockReturnValue({ selective: false, isLoading: false, byDocument: new Map(), pendingDecisions: null });
    getDashboardMock.mockReset();
    listProjectAlertsMock.mockReset();
    useProjectMock.mockReset();
    usePilotFindingsMock.mockReset();
    usePilotFindingsMock.mockReturnValue({ report: null, isLoading: false, error: null, noAnalysis: true });
    useProjectMock.mockReturnValue({
      data: { status: "active" },
      isLoading: false,
      error: null,
    });
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
  });

  it("shows a loading state while project summary is being fetched", () => {
    getDashboardMock.mockReturnValue({
      data: undefined,
      isLoading: true,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectOverviewPage />);

    expect(screen.getByText(/cargando el resumen del proyecto/i)).toBeInTheDocument();
  });

  it("surfaces backend errors instead of rendering stale project data", () => {
    getDashboardMock.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error("boom"),
    });
    listProjectAlertsMock.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: null,
    });

    const { container } = renderWithProviders(<ProjectOverviewPage />);

    // The raw error text is never shown as the message.
    expect(screen.queryByText(/boom/i)).not.toBeInTheDocument();
    expect(screen.getByText(/No se pudo cargar el resumen del proyecto/i)).toBeInTheDocument();
    expect(englishFindings(container)).toEqual([]);
  });

  it("P0 — a null coherence score is NOT EVALUATED (never 0) and an empty alert list is not 'no open alerts'", () => {
    getDashboardMock.mockReturnValue({
      data: { coherence_score: null, sub_scores: {}, alert_count: 0, document_count: 4 },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({ data: { items: [] }, isLoading: false, error: null });

    renderWithProviders(<ProjectOverviewPage />);

    expect(screen.getByTestId("overview-coherence-score")).toHaveTextContent("Sin evaluar");
    expect(screen.getAllByText("Sin evaluar").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByTestId("overview-alerts-not-evaluated")).toHaveTextContent(/no se han evaluado/i);
    expect(screen.queryByText("No hay alertas abiertas")).not.toBeInTheDocument();
  });

  it("P0 — an evaluated project with zero alerts still says 'No open alerts', and a true score of 0 stays 0", () => {
    getDashboardMock.mockReturnValue({
      data: { coherence_score: 0, sub_scores: {}, alert_count: 0, document_count: 4 },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({ data: { items: [] }, isLoading: false, error: null });

    renderWithProviders(<ProjectOverviewPage />);

    expect(screen.getByTestId("overview-coherence-score")).toHaveTextContent("0");
    expect(screen.getByTestId("overview-coherence-score")).not.toHaveTextContent("Sin evaluar");
    expect(screen.getByText("No hay alertas abiertas")).toBeInTheDocument();
  });

  it("P0 — the generated dashboard route withholds stale scores and renders absent exposure honestly", () => {
    getDashboardMock.mockReturnValue({
      data: {
        project_id: "proj_real_001",
        coherence_score: 90,
        evaluation_is_stale: true,
        sub_scores: {},
        alert_count: 0,
        document_count: 4,
      },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({ data: { items: [] }, isLoading: false, error: null });

    renderWithProviders(<ProjectOverviewPage />);

    expect(screen.getByTestId("overview-coherence-score")).toHaveTextContent("Sin evaluar");
    expect(screen.getByTestId("overview-coherence-score")).not.toHaveTextContent("90");
    expect(screen.getByTestId("exposure-panel")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/no disponible.*sin datos/i);
  });

  it("keeps the project overview usable when only the alerts request fails", () => {
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: 87,
        sub_scores: { BUDGET: 37 },
        alert_count: 5,
        document_count: 12,
      },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error("alerts unavailable"),
    });

    renderWithProviders(<ProjectOverviewPage />);

    expect(screen.getAllByText("Índice de coherencia")).toHaveLength(2);
    expect(screen.getByText("Alertas abiertas")).toBeInTheDocument();
    expect(screen.getByText(/las alertas recientes no están disponibles/i)).toBeInTheDocument();
  });

  it("renders coherence, alert, document, and budget summary cards from generated queries", () => {
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: 87,
        sub_scores: { BUDGET: 37 },
        alert_count: 5,
        document_count: 12,
      },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: {
        items: [
          { id: "a1", severity: "critical", status: "open", message: "Delay penalty mismatch", category: "TIME" },
          { id: "a2", severity: "high", status: "open", message: "Missing warranty clause", category: "LEGAL" },
          { id: "a3", severity: "low", status: "resolved", message: "Closed alert", category: "QUALITY" },
        ],
      },
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectOverviewPage />);

    expect(getDashboardMock).toHaveBeenCalledWith("proj_real_001");
    expect(listProjectAlertsMock).toHaveBeenCalledWith("proj_real_001", undefined);
    expect(screen.getAllByText("Índice de coherencia")).toHaveLength(2);
    expect(screen.getAllByText("87")).toHaveLength(2);
    expect(screen.getByText("Alertas abiertas")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByText("Documentos")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getAllByText("Coherencia del presupuesto")).toHaveLength(2);
    expect(screen.getAllByText("37")).toHaveLength(2);
  });

  it("does not crash when the overview transitions from loading to backend data", () => {
    getDashboardMock.mockReturnValue({
      data: undefined,
      isLoading: true,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: undefined,
      isLoading: true,
      error: null,
    });

    const { rerender } = renderWithProviders(<ProjectOverviewPage />);

    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: 88,
        sub_scores: { BUDGET: 72 },
        alert_count: 0,
        document_count: 3,
      },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: { items: [] },
      isLoading: false,
      error: null,
    });

    expect(() => rerender(<ProjectOverviewPage />)).not.toThrow();
    expect(screen.getAllByText("Coherencia del presupuesto")).toHaveLength(2);
  });

  it("renders real project status and an honest placeholder when budget coherence is missing", () => {
    useProjectMock.mockReturnValue({
      data: { status: "draft" },
      isLoading: false,
      error: null,
    });
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: 87,
        sub_scores: { SCOPE: 90 },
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

    renderWithProviders(<ProjectOverviewPage />);

    expect(useProjectMock).toHaveBeenCalledWith("proj_real_001");
    expect(screen.getByText("Borrador")).toBeInTheDocument();
    expect(screen.queryByText("Active")).not.toBeInTheDocument();
    expect(screen.getAllByText("Coherencia del presupuesto")).toHaveLength(2);
    expect(screen.getAllByText("—")).toHaveLength(2);
    expect(screen.getAllByTitle("Requiere un documento de presupuesto")).toHaveLength(2);
  });

  it("renders the compact triplet checklist on the overview", () => {
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: 91,
        sub_scores: { BUDGET: 60 },
        alert_count: 2,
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
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc-contract",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          status: "parsed",
        },
        {
          id: "doc-budget",
          name: "Budget.xlsx",
          type: "budget",
          fileSize: 2048,
          status: "processing",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    renderWithProviders(<ProjectOverviewPage />);

    expect(useProjectDocumentsMock).toHaveBeenCalledWith("proj_real_001");
    expect(screen.getByText(/documentos para evaluar la coherencia/i)).toBeInTheDocument();
    expect(screen.getByText(/contrato: listo/i)).toBeInTheDocument();
    expect(screen.getByText(/presupuesto: en proceso/i)).toBeInTheDocument();
    expect(screen.getByText(/cronograma: no subido/i)).toBeInTheDocument();
  });

  it("B1: an analysed contract says 'Análisis completado · N decisiones pendientes', never 'pendiente de aprobación'", () => {
    getDashboardMock.mockReturnValue({
      data: { coherence_score: null, sub_scores: {}, alert_count: 0, document_count: 1 },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({ data: { items: [] }, isLoading: false, error: null });
    useSelectiveRunMock.mockReturnValue({ selective: true, isLoading: false, byDocument: new Map(), pendingDecisions: 3 });
    useProjectDocumentsMock.mockReturnValue({
      documents: [{ id: "doc-contract", name: "Contract.pdf", type: "contract", fileSize: 1, status: "processing", lifecycleStatus: "review_required" }],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    renderWithProviders(<ProjectOverviewPage />);

    // F5: a B1 Resumen is the report plus one compact documents line; no legacy dashboard.
    expect(screen.getByTestId("overview-documents-line")).toHaveTextContent(
      "Documentos: contrato listo · presupuesto no subido · cronograma no subido",
    );
    expect(screen.getByRole("link", { name: /ver coherencia/i })).toHaveAttribute("href", "/projects/proj_real_001/coherence");
    expect(screen.queryByText(/indicadores del proyecto/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/documentos para evaluar la coherencia/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/alertas recientes/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/pendiente de aprobación/i)).not.toBeInTheDocument();
  });

  it("B1: contract-only Resumen shows the exposure index (validated and projected) and no Coherence score", () => {
    const rows = [
      ["SCOPE", null, null, "INSUFFICIENT_EVIDENCE"], ["BUDGET", 28.6, 39.8, null], ["TIME", 11.3, 11.3, null],
      ["TECHNICAL", null, null, "INSUFFICIENT_EVIDENCE"], ["LEGAL", 44.9, 58.7, null], ["QUALITY", null, 9.5, "PENDING_APPROVAL"],
    ] as const;
    getDashboardMock.mockReturnValue({
      data: {
        project_id: "proj_real_001", coherence_score: null, sub_scores: {}, alert_count: 0, document_count: 1,
        evaluation_is_stale: false,
        exposure: {
          validated: 37.6, projected: 51.9, pending_reason: null,
          unscored_pending_count: 2, coverage_incomplete: true, unexamined_pages: 4,
          sub_scores: rows.map(([dimension, validated, projected, pending_reason]) => ({ dimension, validated, projected, pending_reason })),
        },
      },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({ data: { items: [] }, isLoading: false, error: null });
    useSelectiveRunMock.mockReturnValue({ selective: true, isLoading: false, byDocument: new Map(), pendingDecisions: 20 });
    useProjectDocumentsMock.mockReturnValue({
      documents: [{ id: "doc-contract", name: "Contract.pdf", type: "contract", fileSize: 1, status: "processing", lifecycleStatus: "review_required" }],
      loading: false, error: null, refetch: vi.fn(),
    });

    renderWithProviders(<ProjectOverviewPage />);

    expect(screen.getByTestId("exposure-explainer")).toHaveTextContent(
      "¿Qué mide? Índice de 0 a 100 que indica el nivel de riesgo identificado en cada área del proyecto; no representa un importe económico ni una probabilidad.",
    );
    expect(screen.getByTestId("exposure-validated-help")).toHaveTextContent("Validada: exposición correspondiente a los riesgos ya aceptados o confirmados.");
    expect(screen.getByTestId("exposure-projected-help")).toHaveTextContent("Proyectada: exposición que incluye también los riesgos identificados pendientes de revisión.");
    expect(screen.getByRole("region", { name: "Exposición del proyecto" })).toBeInTheDocument();
    expect(screen.getByTestId("exposure-validated")).toHaveTextContent("37.6");
    expect(screen.getByTestId("exposure-projected")).toHaveTextContent("51.9");
    expect(screen.getByTestId("exposure-dimension-BUDGET")).toHaveTextContent("Presupuesto28.639.8");
    expect(screen.getByTestId("exposure-dimension-SCOPE")).toHaveTextContent("Sin hallazgos en esta área");
    expect(screen.getByTestId("exposure-unscored")).toHaveTextContent("2 hallazgos pendientes sin gravedad: no incluidos en la proyección.");
    expect(screen.getByTestId("exposure-coverage-incomplete")).toHaveTextContent("Análisis con páginas no examinadas (4): la exposición puede estar infravalorada.");
    expect(screen.queryByTestId("overview-coherence-score")).not.toBeInTheDocument();
    expect(screen.queryByText(/indicadores del proyecto/i)).not.toBeInTheDocument();
    expect(screen.getByTestId("overview-documents-line")).toBeInTheDocument();
  });

  it("links to the alerts route from the recent alerts panel", () => {
    getDashboardMock.mockReturnValue({
      data: {
        coherence_score: 91,
        sub_scores: { BUDGET: 60 },
        alert_count: 2,
        document_count: 4,
      },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: { items: [] },
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectOverviewPage />);

    expect(screen.getByRole("link", { name: /ver todas/i })).toHaveAttribute(
      "href",
      "/projects/proj_real_001/alerts",
    );
    expect(screen.getByText(/no hay alertas abiertas/i)).toBeInTheDocument();
  });

  it("JV1-A30d: an active score-withheld alert makes the score 'No disponible', never a number", () => {
    getDashboardMock.mockReturnValue({
      data: { coherence_score: 90, sub_scores: {}, alert_count: 1, document_count: 3 },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: {
        items: [
          {
            id: "a-withheld",
            rule_code: "AUDIT_INCOMPLETE",
            severity: "medium",
            status: "open",
            message: "Coherence Score withheld: missing dimensions schedule",
            category: "SCOPE",
          },
          {
            id: "a-finding",
            rule_code: "AI_EXTRACTED",
            severity: "low",
            severity_status: "UNASSESSED",
            status: "open",
            message: "Penalty without cap",
            category: "LEGAL",
          },
        ],
      },
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectOverviewPage />);

    expect(screen.getByTestId("overview-coherence-score")).toHaveTextContent("No disponible");
    expect(screen.getAllByText("No disponible")).toHaveLength(2);
    expect(screen.queryByText("90")).not.toBeInTheDocument();
    // The unassessed finding's stored placeholder is never shown as "low".
    expect(screen.getByText("Sin evaluar")).toBeInTheDocument();
    expect(screen.queryByText("low")).not.toBeInTheDocument();
  });

  it("JV1-A30d: a resolved score-withheld alert no longer hides the score", () => {
    getDashboardMock.mockReturnValue({
      data: { coherence_score: 90, sub_scores: {}, alert_count: 0, document_count: 3 },
      isLoading: false,
      error: null,
    });
    listProjectAlertsMock.mockReturnValue({
      data: {
        items: [
          {
            id: "a-withheld",
            rule_code: "AUDIT_INCOMPLETE",
            severity: "medium",
            status: "resolved",
            message: "Coherence Score withheld",
            category: "SCOPE",
          },
        ],
      },
      isLoading: false,
      error: null,
    });

    renderWithProviders(<ProjectOverviewPage />);

    expect(screen.getByTestId("overview-coherence-score")).toHaveTextContent("90");
    expect(screen.queryByText("No disponible")).not.toBeInTheDocument();
  });
});
