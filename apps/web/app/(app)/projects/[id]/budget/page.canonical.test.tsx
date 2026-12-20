import {
  fireEvent,
  renderWithProviders,
  screen,
  waitFor,
} from "@/src/tests/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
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

    fireEvent.click(screen.getByRole("button", { name: /add item/i }));
    fireEvent.change(screen.getByLabelText(/^name$/i), {
      target: { value: "Reserva" },
    });
    fireEvent.change(screen.getByLabelText(/^code$/i), {
      target: { value: "MAN-002" },
    });
    fireEvent.change(screen.getByLabelText(/^amount$/i), {
      target: { value: "300" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^create$/i }));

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
      screen.getByRole("button", { name: /edit reserva manual/i }),
    );

    expect(screen.getByLabelText(/^amount$/i)).toHaveValue(250);
    expect(screen.getByLabelText(/^code$/i)).toHaveValue("MAN-001");
  });

  it("clears open forms when the authenticated context or project changes", () => {
    const { rerender } = renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(screen.getByRole("button", { name: /add item/i }));
    fireEvent.change(screen.getByLabelText(/^name$/i), {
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

    fireEvent.click(screen.getByRole("button", { name: /add item/i }));
    fireEvent.change(screen.getByLabelText(/^name$/i), {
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

    fireEvent.click(screen.getByRole("button", { name: /add item/i }));
    fireEvent.change(screen.getByLabelText(/^name$/i), {
      target: { value: "Reserva" },
    });
    fireEvent.change(screen.getByLabelText(/^code$/i), {
      target: { value: "MAN-002" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^create$/i }));

    expect(
      await screen.findByRole("alert", { hidden: true }),
    ).toHaveTextContent("No autorizado");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByLabelText(/^name$/i)).toHaveValue("Reserva");
  });

  it("disables a create submit while the request is pending", async () => {
    let resolve: (() => void) | undefined;
    createItem.mockReturnValueOnce(
      new Promise<void>((done) => {
        resolve = done;
      }),
    );
    renderWithProviders(<ProjectBudgetPage />);

    fireEvent.click(screen.getByRole("button", { name: /add item/i }));
    fireEvent.change(screen.getByLabelText(/^name$/i), {
      target: { value: "Reserva" },
    });
    fireEvent.change(screen.getByLabelText(/^code$/i), {
      target: { value: "MAN-002" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^create$/i }));

    expect(
      await screen.findByRole("button", { name: /saving/i }),
    ).toBeDisabled();
    resolve?.();
  });
});
