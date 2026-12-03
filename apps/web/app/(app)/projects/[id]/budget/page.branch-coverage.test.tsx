/** Test Suite ID: TS-QA-337-BUDGET-PAGE-BRANCH-COV */
import {
  fireEvent,
  renderWithProviders,
  screen,
  waitFor,
} from "@/src/tests/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ProjectBudgetPage from "./page";

const useParamsMock = vi.fn();
const useBudgetMock = vi.fn();
const getDashboardSummaryMock = vi.fn();

vi.mock("next/navigation", () => ({ useParams: () => useParamsMock() }));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({
    orgId: "org-budget",
    userId: "user-budget",
    isLoaded: true,
  }),
}));
vi.mock("@/hooks/useBudget", () => ({
  useBudget: (...args: unknown[]) => useBudgetMock(...args),
}));
vi.mock("@/lib/api/services/dashboard", () => ({
  getDashboardSummary: (...args: unknown[]) => getDashboardSummaryMock(...args),
}));

function hookResult(overrides: Record<string, unknown> = {}) {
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
    useBudgetMock.mockReturnValue(hookResult());
    getDashboardSummaryMock.mockResolvedValue({ categories_v2: null });
  });

  afterEach(() => vi.restoreAllMocks());

  it("renders loading and a recoverable error state", () => {
    useBudgetMock.mockReturnValueOnce(
      hookResult({ budget: null, isLoading: true }),
    );
    const { rerender, container } = renderWithProviders(<ProjectBudgetPage />);
    expect(container.querySelector(".animate-spin")).toBeInTheDocument();

    const refetch = vi.fn();
    useBudgetMock.mockReturnValueOnce(
      hookResult({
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
      hookResult({
        budget: {
          ...hookResult().budget,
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
      hookResult({
        budget: {
          ...hookResult().budget,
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
    useBudgetMock.mockReturnValue(hookResult({ createItem }));
    renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(screen.getByRole("button", { name: /add item/i }));
    fireEvent.change(screen.getByLabelText(/^name$/i), {
      target: { value: "Reserve" },
    });
    fireEvent.change(screen.getByLabelText(/^code$/i), {
      target: { value: "MAN-003" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^create$/i }));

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
      hookResult({
        deleteItem,
        budget: {
          ...hookResult().budget,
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
      hookResult({
        deleteItem,
        budget: {
          ...hookResult().budget,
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
