import { fireEvent, renderWithProviders, screen, waitFor } from "@/src/tests/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ProjectBudgetPage from "./page";

const useParamsMock = vi.fn();
const useBudgetMock = vi.fn();
const getDashboardSummaryMock = vi.fn();

vi.mock("next/navigation", () => ({
  useParams: () => useParamsMock(),
}));

vi.mock("@/hooks/useBudget", () => ({
  useBudget: (...args: unknown[]) => useBudgetMock(...args),
  calculateCategoryBreakdown: () => [],
  calculateVarianceData: () => [],
}));

vi.mock("@/lib/api/services/dashboard", () => ({
  getDashboardSummary: (...args: unknown[]) => getDashboardSummaryMock(...args),
}));

describe("ProjectBudgetPage canonical budget data", () => {
  const createItem = vi.fn().mockResolvedValue(null);

  beforeEach(() => {
    vi.clearAllMocks();
    useParamsMock.mockReturnValue({ id: "project-budget" });
    getDashboardSummaryMock.mockResolvedValue({ categories_v2: null });
    useBudgetMock.mockReturnValue({
      budget: {
        total_budget: 250,
        spent_amount: null,
        remaining_budget: null,
        spent_amount_status: "UNKNOWN",
        currency: "EUR",
        items: [
          { id: "manual-1", project_id: "project-budget", name: "Reserva manual", code: "MAN-001", amount: 250 },
        ],
        source_line_items: [
          {
            document_id: "document-1",
            revision_id: "revision-1",
            source_locator: "Presupuesto!B7",
            unit_sha256: "a".repeat(64),
            name: "Cable de potencia",
            amount: 125.5,
            currency: null,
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
            currency: "EUR",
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
    expect(screen.getByText(/observada en documento/i)).toBeInTheDocument();
    expect(screen.getByText(/gasto real desconocido/i)).toBeInTheDocument();
    expect(screen.getByText(/total declarado en documento/i)).toBeInTheDocument();
    expect(screen.getByText(/moneda desconocida/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /view source/i })).toHaveAttribute(
      "href",
      "/projects/project-budget/evidence?documentId=document-1&revisionId=revision-1&locator=Presupuesto!B7",
    );
  });

  it("sends the required code for a manual budget item", async () => {
    renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(screen.getByRole("button", { name: /add item/i }));
    fireEvent.change(screen.getByLabelText(/^name$/i), { target: { value: "Reserva" } });
    fireEvent.change(screen.getByLabelText(/^code$/i), { target: { value: "MAN-002" } });
    fireEvent.change(screen.getByLabelText(/^amount$/i), { target: { value: "300" } });
    fireEvent.click(screen.getByRole("button", { name: /^create$/i }));

    await waitFor(() => {
      expect(createItem).toHaveBeenCalledWith({ name: "Reserva", code: "MAN-002", amount: 300 });
    });
  });
});
