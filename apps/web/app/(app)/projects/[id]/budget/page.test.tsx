/**
 * Test Suite ID: TASK-1487
 * Route Coverage: canonical budget route uses the backend budget endpoint.
 */
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ProjectBudgetPage from "./page";

const useParamsMock = vi.fn();
const useBudgetMock = vi.fn();
const getDashboardSummaryMock = vi.fn();

vi.mock("next/navigation", () => ({ useParams: () => useParamsMock() }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ orgId: "org-1", userId: "user-1", isLoaded: true }),
}));
vi.mock("@/hooks/useBudget", () => ({
  useBudget: (...args: unknown[]) => useBudgetMock(...args),
}));
vi.mock("@/lib/api/services/dashboard", () => ({
  getDashboardSummary: (...args: unknown[]) => getDashboardSummaryMock(...args),
}));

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
      await screen.findByText("Budget reconciliation"),
    ).toBeInTheDocument();
    expect(getDashboardSummaryMock).toHaveBeenCalledWith("proj-real-budget");
    expect(screen.getByText("20.0% delta")).toBeInTheDocument();
    expect(screen.getByText("1,200")).toBeInTheDocument();
  });
});
