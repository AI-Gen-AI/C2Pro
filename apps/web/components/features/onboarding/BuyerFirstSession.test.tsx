/**
 * Test Suite ID: JAN-FS-02
 * Roadmap Reference: primera sesión guiada del comprador (criterio de enero).
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@/src/tests/test-utils";
import { BuyerFirstSession, firstSessionStorageKey } from "./BuyerFirstSession";

const mock = vi.hoisted(() => ({
  documents: vi.fn(),
  selective: vi.fn(),
  wbs: vi.fn(),
  plan: vi.fn(),
}));

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({ isLoaded: true, userId: "user-1", orgId: "org-1" }),
}));
vi.mock("@/hooks/useProjectDocuments", () => ({
  useProjectDocuments: () => mock.documents(),
}));
vi.mock("@/lib/pilot-review/use-selective-run", () => ({
  useSelectiveRun: () => mock.selective(),
}));
vi.mock("@/hooks/useWBSTree", () => ({
  useWBSTree: () => mock.wbs(),
}));
vi.mock("@/lib/api/generated/procurement-plan/procurement-plan", () => ({
  readProcurementPlanApiV1ProjectsProjectIdProcurementPlanGet: mock.plan,
}));

const readyDocuments = [
  { id: "d1", name: "contrato.pdf", type: "contract", status: "analyzed", lifecycleStatus: "analyzed" },
  { id: "d2", name: "cronograma.xlsx", type: "schedule", status: "parsed", lifecycleStatus: "parsed" },
  { id: "d3", name: "presupuesto.xlsx", type: "budget", status: "parsed", lifecycleStatus: "parsed" },
];

function documentsResult(documents: unknown[], hasData = true) {
  return { documents, hasData, loading: false, error: null, refetch: vi.fn() };
}

beforeEach(() => {
  window.localStorage.clear();
  mock.documents.mockReturnValue(documentsResult([]));
  mock.selective.mockReturnValue({
    selective: false,
    isLoading: false,
    byDocument: new Map(),
    pendingDecisions: null,
  });
  mock.wbs.mockReturnValue({
    items: [],
    totalItems: null,
    coverage: null,
    authority: null,
    isLoading: false,
    isError: false,
    error: null,
    expandedItems: new Set<string>(),
    toggleExpanded: vi.fn(),
    expandAll: vi.fn(),
    collapseAll: vi.fn(),
    refetch: vi.fn(),
  });
  mock.plan.mockResolvedValue({ packages: [] });
});

describe("guía de la primera sesión", () => {
  it("en un proyecto vacío recibe al comprador y le pide el contrato primero", () => {
    render(<BuyerFirstSession projectId="p1" />);

    expect(screen.getByTestId("buyer-first-session")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Empieza por el contrato" })).toBeInTheDocument();
    expect(screen.getByTestId("first-session-progress")).toHaveTextContent("Paso 1 de 6");
    expect(screen.getByTestId("first-session-step-contract")).toHaveAttribute("data-state", "now");
    expect(screen.getByTestId("first-session-step-contract")).toHaveAttribute("aria-current", "step");
    expect(screen.getByTestId("first-session-action-contract")).toHaveAttribute(
      "href",
      "/projects/p1/documents?subir=contrato",
    );
    // Los pasos que aún no tocan no ofrecen botón: solo el actual lo lleva.
    expect(screen.queryByTestId("first-session-action-review")).toBeNull();
  });

  it("no enseña nada mientras la lista de documentos no se ha leído", () => {
    mock.documents.mockReturnValue(documentsResult([], false));
    render(<BuyerFirstSession projectId="p1" />);

    expect(screen.queryByTestId("buyer-first-session")).toBeNull();
  });

  it("con los tres documentos leídos y hallazgos por decidir empuja a la revisión", () => {
    mock.documents.mockReturnValue(documentsResult(readyDocuments));
    mock.selective.mockReturnValue({
      selective: true,
      isLoading: false,
      byDocument: new Map(),
      pendingDecisions: 2,
    });

    render(<BuyerFirstSession projectId="p1" />);

    expect(screen.getByTestId("first-session-progress")).toHaveTextContent("Paso 4 de 6");
    expect(screen.getByTestId("first-session-step-review")).toHaveAttribute("data-state", "now");
    expect(screen.getByTestId("first-session-action-review")).toHaveAttribute(
      "href",
      "/projects/p1/review",
    );
  });

  it("con el contrato ya analizado y las alertas cargando no invita a subirlo otra vez", () => {
    mock.documents.mockReturnValue(
      documentsResult([
        { id: "d1", name: "contrato.pdf", type: "contract", status: "processing", lifecycleStatus: "review_required" },
        readyDocuments[1],
        readyDocuments[2],
      ]),
    );
    mock.selective.mockReturnValue({
      selective: false,
      isLoading: true,
      isError: false,
      byDocument: new Map(),
      pendingDecisions: null,
    });

    render(<BuyerFirstSession projectId="p1" />);

    expect(screen.getByTestId("first-session-step-contract")).toHaveAttribute("data-state", "now");
    expect(screen.getByTestId("first-session-action-contract")).toHaveTextContent("Revisar y aprobar");
    expect(screen.getByTestId("first-session-action-contract")).toHaveAttribute(
      "href",
      "/projects/p1/review",
    );
    expect(screen.queryByText("Sube el contrato")).toBeNull();
  });

  it("si la lectura de alertas falla, el contrato leído sigue llevando a la revisión", () => {
    mock.documents.mockReturnValue(
      documentsResult([
        { id: "d1", name: "contrato.pdf", type: "contract", status: "processing", lifecycleStatus: "review_required" },
        readyDocuments[1],
        readyDocuments[2],
      ]),
    );
    mock.selective.mockReturnValue({
      selective: false,
      isLoading: false,
      isError: true,
      byDocument: new Map(),
      pendingDecisions: null,
    });
    mock.wbs.mockReturnValue({
      items: [],
      totalItems: 1,
      coverage: null,
      authority: { state: "APPROVED_BASELINE", approved: true },
      isLoading: false,
      isError: false,
      error: null,
      expandedItems: new Set<string>(),
      toggleExpanded: vi.fn(),
      expandAll: vi.fn(),
      collapseAll: vi.fn(),
      refetch: vi.fn(),
    });
    mock.plan.mockResolvedValue({ packages: [{ id: "pkg-1" }] });

    render(<BuyerFirstSession projectId="p1" />);

    expect(screen.getByTestId("first-session-action-contract")).toHaveTextContent("Revisar y aprobar");
    expect(screen.queryByTestId("first-session-completed")).toBeNull();
  });

  it("se puede ocultar y no vuelve al recargar el proyecto", () => {
    const { unmount } = render(<BuyerFirstSession projectId="p1" />);

    fireEvent.click(screen.getByTestId("first-session-dismiss"));
    expect(screen.queryByTestId("buyer-first-session")).toBeNull();
    expect(window.localStorage.getItem(firstSessionStorageKey("p1"))).toBe("1");

    unmount();
    render(<BuyerFirstSession projectId="p1" />);
    expect(screen.queryByTestId("buyer-first-session")).toBeNull();
  });

  it("con todo hecho despide al comprador con el plan de compras", async () => {
    mock.documents.mockReturnValue(documentsResult(readyDocuments));
    mock.selective.mockReturnValue({
      selective: true,
      isLoading: false,
      byDocument: new Map(),
      pendingDecisions: 0,
    });
    mock.wbs.mockReturnValue({
      items: [],
      totalItems: 1,
      coverage: null,
      authority: { state: "APPROVED_BASELINE", approved: true },
      isLoading: false,
      isError: false,
      error: null,
      expandedItems: new Set<string>(),
      toggleExpanded: vi.fn(),
      expandAll: vi.fn(),
      collapseAll: vi.fn(),
      refetch: vi.fn(),
    });
    mock.plan.mockResolvedValue({ packages: [{ id: "pkg-1" }] });

    render(<BuyerFirstSession projectId="p1" />);

    const completed = await screen.findByTestId("first-session-completed");
    expect(completed).toHaveTextContent("Primera sesión completada");
    await waitFor(() =>
      expect(screen.getByRole("link", { name: "Ver el plan de compras" })).toHaveAttribute(
        "href",
        "/projects/p1/procurement-plan",
      ),
    );
  });
});
