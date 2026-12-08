import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@/src/tests/test-utils";
import { CoherenceActions } from "./coherence-actions";

const useProjectDocumentsMock = vi.fn();
const evaluateCoherenceMock = vi.fn();
let contractPendingApproval = false;
let selectiveRun = false;

vi.mock("@/lib/pilot-review/use-selective-run", () => ({
  useSelectiveRun: () => ({ selective: selectiveRun, isLoading: false }),
}));

vi.mock("@/hooks/useProjectDocuments", () => ({
  useProjectDocuments: (...args: unknown[]) => useProjectDocumentsMock(...args),
}));

vi.mock("@/hooks/useProjectCoherenceActions", () => ({
  useProjectCoherenceActions: () => ({
    evaluateCoherence: evaluateCoherenceMock,
    rerunAnalysis: vi.fn(),
    contractPendingApproval,
    isEvaluating: false,
    isRerunningAnalysis: false,
  }),
  CONTRACT_ANALYZED_MESSAGE: "Contrato analizado; los hallazgos están en Resumen y Alertas.",
  CONTRACT_PENDING_MESSAGE: "Hay un contrato pendiente de aprobación, así que no se ha evaluado nada.",
}));

describe("CoherenceActions", () => {
  beforeEach(() => {
    useProjectDocumentsMock.mockReset();
    evaluateCoherenceMock.mockReset();
    contractPendingApproval = false;
    selectiveRun = false;
  });

  it("tells the user a contract awaits approval, without a score or an error", () => {
    contractPendingApproval = true;
    useProjectDocumentsMock.mockReturnValue({
      documents: [{ id: "contract", name: "Contract.docx", type: "contract", status: "parsed" }],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<CoherenceActions projectId="proj-real-1" />);

    expect(screen.getByTestId("contract-pending-approval")).toHaveTextContent(
      /contrato pendiente de aprobación/i,
    );
    expect(screen.queryByText(/no se encontr/i)).not.toBeInTheDocument();
  });

  it("B1 run: never says the contract is pending approval; the contract is analysed", () => {
    contractPendingApproval = true;
    selectiveRun = true;
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        { id: "contract", name: "Contract.pdf", type: "contract", status: "processing", lifecycleStatus: "review_required" },
        { id: "budget", name: "B.xlsx", type: "budget", status: "parsed" },
        { id: "schedule", name: "S.xlsx", type: "schedule", status: "parsed" },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<CoherenceActions projectId="proj-real-1" />);

    expect(screen.getByTestId("contract-pending-approval")).toHaveTextContent(
      "Contrato analizado; los hallazgos están en Resumen y Alertas.",
    );
    expect(screen.queryByText(/pendiente de aprobación/i)).not.toBeInTheDocument();
    // An analysed contract with budget and schedule in is a complete triad: evaluation is not blocked.
    expect(screen.getByRole("button", { name: /evaluar coherencia/i })).toBeEnabled();
  });

  it("shows no pending-approval notice by default", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<CoherenceActions projectId="proj-real-1" />);

    expect(screen.queryByTestId("contract-pending-approval")).not.toBeInTheDocument();
  });

  it("disables evaluation until the required triplet is complete", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        { id: "contract", name: "Contract.pdf", type: "contract", status: "parsed" },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<CoherenceActions projectId="proj-real-1" />);

    expect(
      screen.getByRole("button", { name: /evaluar coherencia/i }),
    ).toBeDisabled();
    expect(screen.getByText(/sube el contrato, el presupuesto y el cronograma/i)).toBeInTheDocument();
  });

  it("runs coherence evaluation when the triplet is complete", async () => {
    evaluateCoherenceMock.mockResolvedValueOnce(undefined);
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        { id: "contract", name: "Contract.pdf", type: "contract", status: "parsed" },
        { id: "budget", name: "Budget.xlsx", type: "budget", status: "parsed" },
        { id: "schedule", name: "Schedule.xlsx", type: "schedule", status: "analyzed" },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<CoherenceActions projectId="proj-real-1" />);

    fireEvent.click(screen.getByRole("button", { name: /evaluar coherencia/i }));

    await waitFor(() => expect(evaluateCoherenceMock).toHaveBeenCalledTimes(1));
  });
});
