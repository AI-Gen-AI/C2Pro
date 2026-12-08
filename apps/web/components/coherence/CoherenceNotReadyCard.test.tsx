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
const ready = (type: string) => ({ id: type, type, status: "analyzed", lifecycleStatus: "analyzed" });
const processing = (type: string) => ({ id: type, type, status: "processing", lifecycleStatus: "processing" });
const docs = (documents: unknown[], extra: Record<string, unknown> = {}) =>
  documentsMock.mockReturnValue({ documents, loading: false, error: null, ...extra });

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
    docs([contractAwaiting]);
    const { container } = render(<CoherenceNotReadyCard projectId="p1" />);
    expect(screen.getByRole("heading", { name: "Índice de coherencia no disponible" })).toBeInTheDocument();
    expect(screen.getByTestId("coherence-doc-contract")).toHaveTextContent("Pendiente de aprobación");
    expect(screen.getByTestId("coherence-doc-budget")).toHaveTextContent("No subido");
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent("Siguiente paso: sube el presupuesto y el cronograma.");
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent("pendiente de aprobación en Revisión");
    expect(englishFindings(container)).toEqual([]);
  });

  it("B1 run: analysed contract with N pending decisions; nothing waits for approval", () => {
    docs([contractAwaiting]);
    alertsMock.mockReturnValue({ data: b1List(3), isLoading: false, error: null });
    const { container } = render(<CoherenceNotReadyCard projectId="p1" />);
    expect(screen.getByTestId("coherence-doc-contract")).toHaveTextContent(/Análisis completado/);
    expect(container).not.toHaveTextContent(/pendiente de aprobación/i);
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent(
      "El análisis del contrato ha terminado. Consulta los hallazgos en Resumen y Alertas. Para comparar los tres documentos, sube el presupuesto y el cronograma.",
    );
    expect(screen.getByRole("link", { name: "Ver Resumen" })).toHaveAttribute("href", "/projects/p1");
    expect(screen.getByRole("link", { name: "Ver Alertas" })).toHaveAttribute("href", "/projects/p1/alerts");
    expect(screen.getByRole("link", { name: "Subir presupuesto y cronograma" })).toBeInTheDocument();
    expect(englishFindings(container)).toEqual([]);
  });

  it("B1 run with budget and schedule still processing: the next step is not hidden", () => {
    docs([contractAwaiting, processing("budget"), processing("schedule")]);
    alertsMock.mockReturnValue({ data: b1List(3), isLoading: false, error: null });
    render(<CoherenceNotReadyCard projectId="p1" />);
    const step = screen.getByTestId("coherence-next-step");
    expect(step).toHaveTextContent("El análisis del contrato ha terminado.");
    expect(step).toHaveTextContent("Estamos preparando los documentos. Cuando estén listos, podrás evaluar la coherencia.");
    expect(screen.queryByRole("link", { name: /^Subir/ })).not.toBeInTheDocument();
  });

  it("B1 run with all three present: points at Evaluar coherencia", () => {
    docs([contractAwaiting, ready("budget"), ready("schedule")]);
    alertsMock.mockReturnValue({ data: b1List(3), isLoading: false, error: null });
    render(<CoherenceNotReadyCard projectId="p1" />);
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent(
      "Los tres documentos están disponibles. Pulsa Evaluar coherencia para comprobar si hay datos suficientes.",
    );
  });

  it("while the document list loads it says so and never claims anything is missing", () => {
    docs([], { loading: true });
    const { container } = render(<CoherenceNotReadyCard projectId="p1" />);
    expect(screen.getByTestId("coherence-documents-state")).toHaveTextContent("Cargando los documentos del proyecto…");
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent("Comprobando los documentos del proyecto…");
    expect(container).not.toHaveTextContent(/no subido|siguiente paso|sube/i);
    expect(screen.queryByTestId("coherence-doc-contract")).not.toBeInTheDocument();
  });

  it("when the document list fails it shows the error, not 'no subido'", () => {
    docs([], { error: new Error("offline") });
    const { container } = render(<CoherenceNotReadyCard projectId="p1" />);
    expect(screen.getByRole("alert")).toHaveTextContent("No se pudo cargar la lista de documentos del proyecto.");
    expect(container).not.toHaveTextContent(/no subido/i);
    expect(screen.queryByRole("link", { name: /^Subir/ })).not.toBeInTheDocument();
  });

  it("prefers the backend's missing dimensions even while the list is not known", () => {
    docs([], { error: new Error("offline") });
    render(<CoherenceNotReadyCard projectId="p1" missingDimensions={["schedule", "budget"]} />);
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent("Siguiente paso: sube el presupuesto y el cronograma.");
    expect(screen.queryByTestId("coherence-doc-contract")).not.toBeInTheDocument();
  });

  it("no documents: asks for all three, contract first", () => {
    docs([]);
    render(<CoherenceNotReadyCard projectId="p1" />);
    expect(screen.getByRole("link", { name: "Subir contrato, presupuesto y cronograma" })).toBeInTheDocument();
  });

  it("all three ready (legacy): points at Evaluar coherencia", () => {
    docs(["contract", "budget", "schedule"].map(ready));
    render(<CoherenceNotReadyCard projectId="p1" />);
    expect(screen.getByTestId("coherence-next-step")).toHaveTextContent("pulsa Evaluar coherencia".replace("p", "P"));
    expect(screen.queryByRole("link", { name: /^Subir/ })).not.toBeInTheDocument();
  });
});
