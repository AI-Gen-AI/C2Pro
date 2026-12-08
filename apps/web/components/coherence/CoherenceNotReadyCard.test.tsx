import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { englishFindings } from "@/src/tests/english-sweep";
import { b1List } from "@/src/tests/fixtures/b1-contract";

const documentsMock = vi.hoisted(() => vi.fn());
const alertsMock = vi.hoisted(() => vi.fn());

// vmThreads shares the module cache between files of one worker: load the card fresh, after our mocks, so it never
// binds to another file's mock of the same hooks.
let CoherenceNotReadyCard: typeof import("./CoherenceNotReadyCard").CoherenceNotReadyCard;

const contractAwaiting = { id: "c1", type: "contract", status: "processing", lifecycleStatus: "review_required" };

describe("CoherenceNotReadyCard", () => {
  beforeEach(async () => {
    vi.resetModules();
    vi.doMock("@/hooks/useProjectDocuments", () => ({ useProjectDocuments: (...a: unknown[]) => documentsMock(...a) }));
    vi.doMock("@/lib/api/generated/alerts/alerts", () => ({
      useListProjectAlertsApiV1AlertsProjectsProjectIdGet: (...a: unknown[]) => alertsMock(...a),
    }));
    ({ CoherenceNotReadyCard } = await import("./CoherenceNotReadyCard"));
    documentsMock.mockReset();
    alertsMock.mockReset();
    alertsMock.mockReturnValue({ data: { items: [] }, isLoading: false, error: null });
  });

  it("legacy run: the contract pending approval is named and asks for the missing documents", () => {
    documentsMock.mockReturnValue({ documents: [contractAwaiting] });
    const { container } = render(<CoherenceNotReadyCard projectId="p1" />);
    expect(screen.getByTestId("coherence-doc-contract")).toHaveTextContent("Pendiente de aprobación");
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent("sube el cronograma y el presupuesto");
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent("pendiente de aprobación en Revisión");
    expect(englishFindings(container)).toEqual([]);
  });

  it("B1 run: the contract is analysed, nothing waits for approval, findings are in Resumen y Alertas", () => {
    documentsMock.mockReturnValue({ documents: [contractAwaiting] });
    alertsMock.mockReturnValue({ data: b1List(3), isLoading: false, error: null });
    const { container } = render(<CoherenceNotReadyCard projectId="p1" />);
    expect(screen.getByTestId("coherence-doc-contract")).toHaveTextContent("Analizado");
    expect(container).not.toHaveTextContent(/pendiente de aprobación/i);
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent(
      "Contrato analizado; los hallazgos están en Resumen y Alertas.",
    );
    expect(screen.getByRole("link", { name: "Ver Resumen" })).toHaveAttribute("href", "/projects/p1");
    expect(screen.getByRole("link", { name: "Ver Alertas" })).toHaveAttribute("href", "/projects/p1/alerts");
    expect(screen.getByRole("link", { name: /subir cronograma y presupuesto/i })).toBeInTheDocument();
    expect(englishFindings(container)).toEqual([]);
  });

  it("prefers the backend's missing dimensions and hides the rows while the document list is not known", () => {
    documentsMock.mockReturnValue({ documents: [], loading: false, error: new Error("offline") });
    render(<CoherenceNotReadyCard projectId="p1" missingDimensions={["schedule", "budget"]} />);
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent("Siguiente paso: sube el cronograma y el presupuesto.");
    expect(screen.queryByTestId("coherence-doc-contract")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /subir cronograma y presupuesto/i })).toBeInTheDocument();
  });

  it("no documents: asks for all three", () => {
    documentsMock.mockReturnValue({ documents: [] });
    render(<CoherenceNotReadyCard projectId="p1" />);
    expect(screen.getByRole("link", { name: /subir contrato, cronograma y presupuesto/i })).toBeInTheDocument();
  });

  it("all three ready: points at Evaluar coherencia", () => {
    documentsMock.mockReturnValue({
      documents: ["contract", "budget", "schedule"].map((type) => ({ id: type, type, status: "analyzed", lifecycleStatus: "analyzed" })),
    });
    render(<CoherenceNotReadyCard projectId="p1" />);
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent("pulsa Evaluar coherencia");
    expect(screen.queryByRole("link", { name: /subir/i })).not.toBeInTheDocument();
  });
});
