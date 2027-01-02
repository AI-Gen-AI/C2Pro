import {
  fireEvent,
  renderWithProviders,
  screen,
  waitFor,
} from "@/src/tests/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ProjectBudgetPage from "./legacy-budget";

const useParamsMock = vi.fn();
const useBudgetMock = vi.fn();
const getDashboardSummaryMock = vi.fn();
const useAuthMock = vi.fn();

vi.mock("next/navigation", () => ({
  useParams: () => useParamsMock(),
}));

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => useAuthMock(),
}));

vi.mock("@/hooks/useBudget", () => ({
  useBudget: (...args: unknown[]) => useBudgetMock(...args),
  calculateCategoryBreakdown: () => [],
  calculateVarianceData: () => [],
}));

vi.mock("@/lib/api/services/dashboard", () => ({
  getDashboardSummary: (...args: unknown[]) => getDashboardSummaryMock(...args),
}));

beforeEach(() => {
  useAuthMock.mockReturnValue({
    orgId: "org-budget",
    userId: "user-budget",
    isLoaded: true,
  });
});

describe("ProjectBudgetPage canonical budget data", () => {
  const createItem = vi.fn().mockResolvedValue(null);

  beforeEach(() => {
    vi.clearAllMocks();
    useParamsMock.mockReturnValue({ id: "project-budget" });
    useAuthMock.mockReturnValue({
      orgId: "org-budget",
      userId: "user-budget",
      isLoaded: true,
    });
    getDashboardSummaryMock.mockResolvedValue({ categories_v2: null });
    useBudgetMock.mockReturnValue({
      budget: {
        total_budget: "250.00",
        spent_amount: null,
        remaining_budget: null,
        spent_amount_status: "UNKNOWN",
        currency: "EUR",
        items: [
          {
            id: "manual-1",
            project_id: "project-budget",
            name: "Reserva manual",
            code: "MAN-001",
            amount: "250.00",
          },
        ],
        source_line_items: [
          {
            document_id: "document-1",
            revision_id: "revision-1",
            source_locator: "Presupuesto!B7",
            unit_sha256: "a".repeat(64),
            name: "Cable de potencia",
            amount: "125.50",
            currency: null,
            status: "OBSERVED",
          },
          {
            document_id: "document-1",
            revision_id: "revision-1",
            source_locator: "Presupuesto!B8",
            unit_sha256: "c".repeat(64),
            name: "Material sin ISO",
            amount: "42.00",
            currency: "Euros",
            status: "OBSERVED",
          },
        ],
        declared_totals: [
          {
            document_id: "document-1",
            revision_id: "revision-1",
            source_locator: "Presupuesto!B18",
            unit_sha256: "b".repeat(64),
            amount: 125.5,
            currency: "EUR ",
            status: "OBSERVED",
          },
        ],
      },
      isLoading: false,
      isError: false,
      error: null,
      createItem,
      updateItem: vi.fn(),
      deleteItem: vi.fn(),
      selectedItem: null,
      setSelectedItem: vi.fn(),
    });
  });

  it("keeps document rows observed and marks real spend as unknown", () => {
    renderWithProviders(<ProjectBudgetPage />);

    expect(screen.getByText("Cable de potencia")).toBeInTheDocument();
    expect(screen.getByText("Presupuesto!B7")).toBeInTheDocument();
    expect(screen.getAllByText(/observada en documento/i)).toHaveLength(3);
    expect(screen.getByText(/gasto real desconocido/i)).toBeInTheDocument();
    expect(
      screen.getByText(/total declarado en documento/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/moneda desconocida/i)).toBeInTheDocument();
    expect(screen.getByText(/moneda no reconocida/i)).toBeInTheDocument();
    expect(screen.getByText(/€125\.5/)).toBeInTheDocument();
    expect(
      screen.getAllByRole("link", { name: /view source/i })[0],
    ).toHaveAttribute(
      "href",
      "/projects/project-budget/evidence?documentId=document-1&revisionId=revision-1&locator=Presupuesto!B7",
    );
  });

  it("sends the required code for a manual budget item", async () => {
    renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(screen.getByRole("button", { name: /añadir partida/i }));
    fireEvent.change(screen.getByLabelText(/^nombre$/i), {
      target: { value: "Reserva" },
    });
    fireEvent.change(screen.getByLabelText(/^código$/i), {
      target: { value: "MAN-002" },
    });
    fireEvent.change(screen.getByLabelText(/^importe$/i), {
      target: { value: "300" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^crear$/i }));

    await waitFor(() => {
      expect(createItem).toHaveBeenCalledWith({
        name: "Reserva",
        code: "MAN-002",
        amount: 300,
      });
    });
  });

  it("edits a Decimal string amount without treating it as a numeric-only fixture", () => {
    renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(
      screen.getByRole("button", { name: /editar reserva manual/i }),
    );

    expect(screen.getByLabelText(/^importe$/i)).toHaveValue(250);
    expect(screen.getByLabelText(/^código$/i)).toHaveValue("MAN-001");
  });

  it("clears open forms when the authenticated context or project changes", () => {
    const { rerender } = renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(screen.getByRole("button", { name: /añadir partida/i }));
    fireEvent.change(screen.getByLabelText(/^nombre$/i), {
      target: { value: "Datos del actor anterior" },
    });
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    useAuthMock.mockReturnValue({
      orgId: "org-next",
      userId: "user-next",
      isLoaded: true,
    });
    rerender(<ProjectBudgetPage />);

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(
      screen.queryByDisplayValue("Datos del actor anterior"),
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /añadir partida/i }));
    fireEvent.change(screen.getByLabelText(/^nombre$/i), {
      target: { value: "Datos del proyecto anterior" },
    });
    useParamsMock.mockReturnValue({ id: "project-next" });
    rerender(<ProjectBudgetPage />);

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(
      screen.queryByDisplayValue("Datos del proyecto anterior"),
    ).not.toBeInTheDocument();
  });

  it("keeps the form open and shows a mutation error", async () => {
    createItem.mockRejectedValueOnce(new Error("No autorizado"));
    renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(screen.getByRole("button", { name: /añadir partida/i }));
    fireEvent.change(screen.getByLabelText(/^nombre$/i), {
      target: { value: "Reserva" },
    });
    fireEvent.change(screen.getByLabelText(/^código$/i), {
      target: { value: "MAN-002" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^crear$/i }));

    expect(
      await screen.findByRole("alert", { hidden: true }),
    ).toHaveTextContent("No autorizado");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByLabelText(/^nombre$/i)).toHaveValue("Reserva");
  });

  it("disables a create submit while the request is pending", async () => {
    let resolve: (() => void) | undefined;
    createItem.mockReturnValueOnce(
      new Promise<void>((done) => {
        resolve = done;
      }),
    );
    renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(screen.getByRole("button", { name: /añadir partida/i }));
    fireEvent.change(screen.getByLabelText(/^nombre$/i), {
      target: { value: "Reserva" },
    });
    fireEvent.change(screen.getByLabelText(/^código$/i), {
      target: { value: "MAN-002" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^crear$/i }));

    expect(
      await screen.findByRole("button", { name: /saving/i }),
    ).toBeDisabled();
    resolve?.();
  });
});

// Existing TASK-1487 and TS-QA-337 cases for the legacy budget view.
function budgetResponse() {
  return {
    project_id: "proj-real-budget",
    items: [
      {
        id: "manual-1",
        project_id: "proj-real-budget",
        name: "Cable reserve",
        code: "MAN-001",
        amount: "3200000.00",
      },
    ],
    source_line_items: [],
    declared_totals: [],
    total_budget: "3200000.00",
    spent_amount: null,
    remaining_budget: null,
    spent_amount_status: "UNKNOWN",
    spent_amount_cost_authority: false,
    currency: "EUR",
  };
}

function hookResult(budget = budgetResponse()) {
  return {
    budget,
    isLoading: false,
    isError: false,
    error: null,
    createItem: vi.fn(),
    updateItem: vi.fn(),
    deleteItem: vi.fn(),
    selectedItem: null,
    setSelectedItem: vi.fn(),
    refetch: vi.fn(),
  };
}

describe("ProjectBudgetPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useParamsMock.mockReturnValue({ id: "proj-real-budget" });
    useBudgetMock.mockReturnValue(hookResult());
    getDashboardSummaryMock.mockResolvedValue({ categories_v2: null });
  });

  it("renders canonical manual data and never presents planned budget as real spend", () => {
    renderWithProviders(<ProjectBudgetPage />);

    expect(useBudgetMock).toHaveBeenCalledWith({
      projectId: "proj-real-budget",
    });
    expect(screen.getByTestId("total-budget")).toHaveTextContent("€3,200,000");
    expect(screen.getByTestId("spent-amount")).toHaveTextContent(
      "Gasto real desconocido",
    );
    expect(screen.getByTestId("spent-amount")).not.toHaveTextContent(
      "€3,200,000",
    );
    expect(screen.getByText("MAN-001")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /open audit report/i }),
    ).toHaveAttribute("href", "/projects/proj-real-budget/report");
  });

  it("renders reconciliation only from the dashboard category payload", async () => {
    getDashboardSummaryMock.mockResolvedValue({
      categories_v2: {
        categories: [
          {
            category: "BUDGET",
            status: "scored",
            coherence_score: 78,
            evidence_coverage: 0.8,
            technical_reliability: 0.92,
            evidence_freshness: 0.9,
            applicability_reason: "Budget evidence found",
            score_explanation: null,
            detected_conflicts: [
              {
                rule_id: "DET-BUD-SUM",
                raw_data: {
                  stated_total: 1500,
                  items_sum: 1200,
                  contract_total: 1600,
                  deviation_pct: 20,
                },
              },
            ],
            recommendation: "Review budget totals.",
          },
        ],
      },
    });

    renderWithProviders(<ProjectBudgetPage />);

    expect(
      await screen.findByText("Conciliación del presupuesto"),
    ).toBeInTheDocument();
    expect(getDashboardSummaryMock).toHaveBeenCalledWith("proj-real-budget");
    expect(screen.getByText("20,0 % de desviación")).toBeInTheDocument();
    expect(screen.getByText("1200")).toBeInTheDocument();
  });
});

function branchHookResult(overrides: Record<string, unknown> = {}) {
  return {
    budget: {
      project_id: "proj-budget",
      total_budget: "100000.00",
      spent_amount: null,
      remaining_budget: null,
      spent_amount_status: "UNKNOWN",
      spent_amount_cost_authority: false,
      currency: "EUR",
      items: [],
      source_line_items: [],
      declared_totals: [],
    },
    isLoading: false,
    isError: false,
    error: null,
    createItem: vi.fn(),
    updateItem: vi.fn(),
    deleteItem: vi.fn(),
    selectedItem: null,
    setSelectedItem: vi.fn(),
    refetch: vi.fn(),
    ...overrides,
  };
}

describe("ProjectBudgetPage branch coverage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useParamsMock.mockReturnValue({ id: "proj-budget" });
    useBudgetMock.mockReturnValue(branchHookResult());
    getDashboardSummaryMock.mockResolvedValue({ categories_v2: null });
  });

  afterEach(() => vi.restoreAllMocks());

  it("renders loading and a recoverable error state", () => {
    useBudgetMock.mockReturnValueOnce(
      branchHookResult({ budget: null, isLoading: true }),
    );
    const { rerender, container } = renderWithProviders(<ProjectBudgetPage />);
    expect(container.querySelector(".animate-spin")).toBeInTheDocument();

    const refetch = vi.fn();
    useBudgetMock.mockReturnValueOnce(
      branchHookResult({
        budget: null,
        isError: true,
        error: new Error("Red caída"),
        refetch,
      }),
    );
    rerender(<ProjectBudgetPage />);
    expect(screen.getByText("Red caída")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /reintentar/i }));
    expect(refetch).toHaveBeenCalledOnce();
  });

  it("renders manual rows and leaves source observations separate", () => {
    useBudgetMock.mockReturnValue(
      branchHookResult({
        budget: {
          ...branchHookResult().budget,
          items: [
            {
              id: "item-1",
              project_id: "proj-budget",
              name: "Concrete",
              code: "MAN-001",
              amount: "50000.00",
            },
          ],
          source_line_items: [
            {
              document_id: "doc-1",
              revision_id: "rev-1",
              source_locator: "A1",
              unit_sha256: "a".repeat(64),
              name: "Observed concrete",
              amount: "45000.00",
              currency: "EUR",
              status: "OBSERVED",
            },
          ],
        },
      }),
    );

    renderWithProviders(<ProjectBudgetPage />);
    expect(screen.getByText("Concrete")).toBeInTheDocument();
    expect(screen.getByText("MAN-001")).toBeInTheDocument();
    expect(screen.getByText("Observed concrete")).toBeInTheDocument();
    expect(screen.getByText("Observada en documento")).toBeInTheDocument();
  });

  it("does not assign a project currency when the source currency is absent", () => {
    useBudgetMock.mockReturnValue(
      branchHookResult({
        budget: {
          ...branchHookResult().budget,
          currency: undefined,
          total_budget: "0",
        },
      }),
    );

    renderWithProviders(<ProjectBudgetPage />);
    expect(screen.getByTestId("total-budget")).toHaveTextContent(
      "Moneda desconocida",
    );
    expect(screen.getByTestId("total-budget")).not.toHaveTextContent("€0");
  });

  it("opens the manual form and keeps it available for a valid code", async () => {
    const createItem = vi.fn().mockResolvedValue(null);
    useBudgetMock.mockReturnValue(branchHookResult({ createItem }));
    renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(screen.getByRole("button", { name: /añadir partida/i }));
    fireEvent.change(screen.getByLabelText(/^nombre$/i), {
      target: { value: "Reserve" },
    });
    fireEvent.change(screen.getByLabelText(/^código$/i), {
      target: { value: "MAN-003" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^crear$/i }));

    await waitFor(() =>
      expect(createItem).toHaveBeenCalledWith({
        name: "Reserve",
        code: "MAN-003",
        amount: 0,
      }),
    );
  });

  it("deletes only after confirmation", async () => {
    const deleteItem = vi.fn().mockResolvedValue(true);
    vi.spyOn(window, "confirm").mockReturnValue(true);
    useBudgetMock.mockReturnValue(
      branchHookResult({
        deleteItem,
        budget: {
          ...branchHookResult().budget,
          items: [
            {
              id: "item-delete",
              project_id: "proj-budget",
              name: "Delete me",
              code: "MAN-004",
              amount: "1",
            },
          ],
        },
      }),
    );
    renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(screen.getByRole("button", { name: /delete delete me/i }));
    await waitFor(() => expect(deleteItem).toHaveBeenCalledWith("item-delete"));
  });

  it("does not delete when the user cancels confirmation", () => {
    const deleteItem = vi.fn();
    vi.spyOn(window, "confirm").mockReturnValue(false);
    useBudgetMock.mockReturnValue(
      branchHookResult({
        deleteItem,
        budget: {
          ...branchHookResult().budget,
          items: [
            {
              id: "item-keep",
              project_id: "proj-budget",
              name: "Keep me",
              code: "MAN-005",
              amount: "1",
            },
          ],
        },
      }),
    );
    renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(screen.getByRole("button", { name: /delete keep me/i }));
    expect(deleteItem).not.toHaveBeenCalled();
  });
});
