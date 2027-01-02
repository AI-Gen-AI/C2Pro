import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@/src/tests/test-utils";

const pushMock = vi.fn();
const useProjectDocumentsMock = vi.fn();
const useProjectMock = vi.fn();
const mutateAsyncMock = vi.fn();
const useDeleteDocumentMock = vi.fn();
const apiClientPostMock = vi.fn();
const apiClientPatchMock = vi.fn();
const apiClientGetMock = vi.fn();
const showToastMock = vi.fn();
const evaluateCoherenceMock = vi.fn();

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "proj_real_001" }),
  useRouter: () => ({
    push: pushMock,
    replace: vi.fn(),
  }),
  // La guía de primera sesión puede llegar con ?subir=<tipo>; sin parámetro no abre nada.
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/hooks/useProjectDocuments", () => ({
  useProjectDocuments: (...args: unknown[]) => useProjectDocumentsMock(...args),
}));

let selectiveByDocument = new Map<string, { documentId: string; revisionId: string; pendingDecisions: number | null }>();
vi.mock("@/lib/pilot-review/use-selective-run", () => ({
  useSelectiveRun: () => ({
    selective: selectiveByDocument.size > 0,
    isLoading: false,
    byDocument: selectiveByDocument,
    pendingDecisions: [...selectiveByDocument.values()].reduce((sum, s) => sum + (s.pendingDecisions ?? 0), 0),
  }),
}));

vi.mock("@/hooks/useProject", () => ({
  useProject: (...args: unknown[]) => useProjectMock(...args),
}));

vi.mock("@/hooks/useProjectCoherenceActions", () => ({
  useProjectCoherenceActions: () => ({
    evaluateCoherence: evaluateCoherenceMock,
    rerunAnalysis: vi.fn(),
    isEvaluating: false,
    isRerunningAnalysis: false,
  }),
}));

vi.mock("@/lib/api/generated/documents/documents", () => ({
  useDeleteDocumentEndpointApiV1DocumentsDocumentIdDelete: (...args: unknown[]) =>
    useDeleteDocumentMock(...args),
}));

vi.mock("@/lib/api/client", () => ({
  apiClient: {
    post: (...args: unknown[]) => apiClientPostMock(...args),
    patch: (...args: unknown[]) => apiClientPatchMock(...args),
    get: (...args: unknown[]) => apiClientGetMock(...args),
  },
}));

const hasPermissionMock = vi.fn();
vi.mock("@/lib/clerk-tenant", () => ({
  useUserRole: () => ({ hasPermission: (...args: unknown[]) => hasPermissionMock(...args) }),
}));

vi.mock("@/lib/ui/toast", () => ({
  showToast: (...args: unknown[]) => showToastMock(...args),
}));

vi.mock("@/components/features/analysis/AnalysisProgressTracker", () => ({
  AnalysisProgressTracker: ({ projectId }: { projectId: string }) => (
    <div>Analysis progress for {projectId}</div>
  ),
}));

vi.mock("@/components/features/documents/DocumentUploadDropzone", () => ({
  DocumentUploadDropzone: ({
    onUploadComplete,
    onPartialUploadAccepted,
    defaultType,
  }: {
    onUploadComplete?: () => void;
    onPartialUploadAccepted?: () => void;
    defaultType?: string;
  }) => (
    <div>
      <div>Upload Dropzone</div>
      <div>Default upload type: {defaultType ?? "none"}</div>
      <button type="button" onClick={onUploadComplete}>
        Finish Upload
      </button>
      <button type="button" onClick={onPartialUploadAccepted}>
        Partial Upload Accepted
      </button>
    </div>
  ),
}));

import ProjectDocumentsPage from "./page";

describe("ProjectDocumentsPage", () => {
  beforeEach(() => {
    hasPermissionMock.mockReset();
    hasPermissionMock.mockReturnValue(true);
    pushMock.mockReset();
    selectiveByDocument = new Map();
    useProjectDocumentsMock.mockReset();
    useProjectMock.mockReset();
    mutateAsyncMock.mockReset();
    useDeleteDocumentMock.mockReset();
    apiClientPostMock.mockReset();
    apiClientPatchMock.mockReset();
    apiClientGetMock.mockReset();
    showToastMock.mockReset();
    evaluateCoherenceMock.mockReset();
    useProjectMock.mockReturnValue({
      data: {
        id: "proj_real_001",
        name: "Atlas Ridge",
      },
    });
    useDeleteDocumentMock.mockReturnValue({
      mutateAsync: (...args: unknown[]) => mutateAsyncMock(...args),
    });
  });

  it("shows the fetched project name instead of the raw route id in the page subtitle", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByText("Proyecto: Atlas Ridge")).toBeInTheDocument();
    expect(
      screen.queryByText("Proyecto: proj_real_001"),
    ).not.toBeInTheDocument();
  });

  it("shows an empty state when the backend returns no documents", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(
      screen.getByText("Aún no has subido documentos. Sube el contrato para iniciar la revisión."),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Contract Amendment v2.pdf"),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Mostrando 0 de 0 documentos")).toBeInTheDocument();
  });

  it("does not show the empty-project state when filters hide real backend documents", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_real_001",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "parsed",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    fireEvent.change(screen.getByPlaceholderText("Buscar documentos..."), {
      target: { value: "no-match" },
    });

    expect(
      screen.queryByText("Aún no has subido documentos. Sube el contrato para iniciar la revisión."),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Ningún documento coincide con los filtros actuales")).toBeInTheDocument();
    expect(screen.getByText("Mostrando 0 de 1 documentos")).toBeInTheDocument();
  });

  it("shows uploaded documents returned by the backend", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_real_001",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "parsed",
        },
        {
          id: "doc_real_002",
          name: "Schedule.xlsx",
          type: "schedule",
          fileSize: 4096,
          uploadedAt: new Date("2026-03-17T09:00:00Z"),
          status: "processing",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByText("Contract.pdf")).toBeInTheDocument();
    expect(screen.getByText("Schedule.xlsx")).toBeInTheDocument();
    expect(screen.getByText("Mostrando 2 de 2 documentos")).toBeInTheDocument();
    expect(
      screen.queryByText("Aún no has subido documentos. Sube el contrato para iniciar la revisión."),
    ).not.toBeInTheDocument();
  });

  it.each([
    [1, "<1 KB"],
    [51, "<1 KB"],
    [512, "<1 KB"],
    [1023, "<1 KB"],
    [1024, "1 KB"],
    [2048, "2 KB"],
    [1024 * 1024, "1.0 MB"],
    [undefined, "Unknown size"],
  ])("shows %s bytes as %s in the Documents table", (fileSize, expected) => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [{ id: "doc-size", name: "Sintetico.xlsx", type: "schedule", status: "parsed", fileSize }],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    render(<ProjectDocumentsPage />);
    const row = within(screen.getByTestId("document-row-doc-size"));
    expect(row.getByRole("cell", { name: expected })).toBeInTheDocument();
  });

  it("labels a real technical_spec document distinctly instead of Other", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_technical_001",
          name: "Technical-Specification.docx",
          type: "technical_spec",
          fileSize: 2048,
          uploadedAt: new Date("2026-10-29T09:00:00Z"),
          status: "parsed",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);
    expect(screen.getByTestId("document-row-doc_technical_001")).toHaveTextContent(
      "Especificación técnica",
    );
    expect(screen.getByText("Mostrando 1 de 1 documentos")).toBeInTheDocument();
  });

  it("offers the fourth Technical specification input without changing the coherence triplet", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);
    const fourthSlot = screen.getByTestId("technical-specification-slot");
    expect(fourthSlot).toHaveTextContent("Cuarta fuente del proyecto");
    expect(fourthSlot).toHaveTextContent("tríada contrato–presupuesto–cronograma");
    fireEvent.click(within(fourthSlot).getByRole("button", { name: /subir especificación técnica/i }));
    expect(screen.getByText("Default upload type: technical_spec")).toBeInTheDocument();
  });

  it("shows Technical specification as registered, not as completed analysis", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_technical_001",
          name: "Technical-Specification.docx",
          type: "technical_spec",
          fileSize: 1024,
          status: "processing",
          lifecycleStatus: "processing",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);
    const fourthSlot = screen.getByTestId("technical-specification-slot");
    expect(within(fourthSlot).getByTestId("technical-specification-present")).toHaveTextContent(
      "En el registro de documentos",
    );
    expect(within(fourthSlot).queryByRole("button", { name: /subir especificación técnica/i })).not.toBeInTheDocument();
    expect(screen.getByTestId("document-row-doc_technical_001")).toHaveTextContent("En proceso");
  });

  it("shows analysis progress while documents are still processing", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_real_002",
          name: "Schedule.xlsx",
          type: "schedule",
          fileSize: 4096,
          uploadedAt: new Date("2026-03-17T09:00:00Z"),
          status: "processing",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByText("Analysis progress for proj_real_001")).toBeInTheDocument();
  });

  it("renders summary counters from backend document statuses", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_real_001",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "parsed",
        },
        {
          id: "doc_real_002",
          name: "Schedule.xlsx",
          type: "schedule",
          fileSize: 4096,
          uploadedAt: new Date("2026-03-17T09:00:00Z"),
          status: "processing",
        },
        {
          id: "doc_real_003",
          name: "Budget.csv",
          type: "budget",
          fileSize: 1024,
          uploadedAt: new Date("2026-03-16T09:00:00Z"),
          status: "failed",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByLabelText("Total de documentos")).toHaveTextContent("3");
    // Without a lifecycle state, a parsed document is never presented as analyzed.
    expect(screen.getByLabelText("Analizados")).toHaveTextContent("0");
    expect(screen.getByLabelText("Pendientes de análisis")).toHaveTextContent("1");
    expect(screen.getByLabelText("Subidos o en proceso")).toHaveTextContent("2");
    expect(screen.getByLabelText("Errores")).toHaveTextContent("0");
    expect(screen.getByText("Mostrando 3 de 3 documentos")).toBeInTheDocument();
    expect(screen.getByTestId("document-row-doc_real_001")).toHaveTextContent("Leído");
    expect(screen.getByTestId("document-row-doc_real_001")).not.toHaveTextContent("Analizado");
    expect(screen.getByTestId("document-row-doc_real_002")).toHaveTextContent("En proceso");
    expect(screen.getByText("0 analizados")).toBeInTheDocument();
  });

  it("labels each document by its lifecycle without conflating parsed, pending and analyzed", () => {
    const lifecycle = [
      ["doc_uploaded", "uploaded", "queued", "Subido"],
      ["doc_processing", "processing", "processing", "En proceso"],
      ["doc_parsed", "parsed", "parsed", "Leído"],
      ["doc_pending", "analysis_pending", "processing", "Análisis pendiente"],
      ["doc_analyzed", "analyzed", "parsed", "Analizado"],
      ["doc_error", "error", "error", "Error"],
    ] as const;
    useProjectDocumentsMock.mockReturnValue({
      documents: lifecycle.map(([id, lifecycleStatus, status]) => ({
        id,
        name: `${id}.pdf`,
        type: "contract",
        fileSize: 10,
        uploadedAt: new Date("2026-03-18T09:00:00Z"),
        status,
        lifecycleStatus,
      })),
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    for (const [id, , , label] of lifecycle) {
      expect(screen.getByTestId(`document-row-${id}`)).toHaveTextContent(label);
    }
    expect(screen.getByTestId("document-row-doc_parsed")).not.toHaveTextContent("Analizado");
    expect(screen.getByTestId("document-row-doc_pending")).not.toHaveTextContent("Analizado");
    expect(screen.getByLabelText("Total de documentos")).toHaveTextContent("6");
    expect(screen.getByLabelText("Analizados")).toHaveTextContent("1");
    expect(screen.getByLabelText("Pendientes de análisis")).toHaveTextContent("2");
    expect(screen.getByLabelText("Subidos o en proceso")).toHaveTextContent("2");
    expect(screen.getByLabelText("Errores")).toHaveTextContent("1");
    expect(screen.getByText("1 analizados")).toBeInTheDocument();
  });

  it("shows a review CTA to the exact item and stops the processing spinner when a single review is pending (#712)", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_review",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "processing",
          lifecycleStatus: "review_required",
          statusDetail: "Analysis completed and is waiting for a human review decision.",
          retryable: false,
          reviewCount: 1,
          reviewItemId: "11111111-1111-1111-1111-111111111111",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByTestId("document-row-doc_review")).toHaveTextContent("Requiere revisión");
    expect(screen.getByTestId("document-row-doc_review")).not.toHaveTextContent(/pendiente de aprobación/i);
    expect(
      screen.getByText("Análisis completado. Revisa los hallazgos que requieren tu decisión."),
    ).toBeInTheDocument();
    // Never "Analysis has not started" -- analysis ran and is paused on a human.
    expect(screen.getByTestId("document-row-doc_review")).not.toHaveTextContent(/not started/i);
    expect(
      screen.queryByRole("button", { name: /reintentar el procesamiento de contract\.pdf/i }),
    ).not.toBeInTheDocument();
    const reviewLink = screen.getByRole("link", { name: /revisar contract\.pdf/i });
    expect(reviewLink).toHaveAttribute(
      "href",
      "/projects/proj_real_001/review?itemId=11111111-1111-1111-1111-111111111111",
    );
    // A document paused for review is not active processing: no polling tracker.
    expect(screen.queryByText("Analysis progress for proj_real_001")).not.toBeInTheDocument();
  });

  it("routes to the project review queue instead of guessing when more than one review is pending (#712)", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_review_multi",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "processing",
          lifecycleStatus: "review_required",
          reviewCount: 2,
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    const reviewLink = screen.getByRole("link", { name: /abrir la cola de revisión de contract\.pdf/i });
    expect(reviewLink).toHaveAttribute("href", "/projects/proj_real_001/review");
    expect(reviewLink).toHaveTextContent("Revisar (2)");
  });

  it("B1: a selective-review contract says 'Análisis completado · N decisiones pendientes', never 'Requiere revisión'", () => {
    selectiveByDocument = new Map([["doc_b1", { documentId: "doc_b1", revisionId: "rev_1", pendingDecisions: 4 }]]);
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_b1",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "processing",
          lifecycleStatus: "review_required",
          statusDetail: "Analysis completed and is waiting for a human review decision.",
          retryable: false,
          reviewCount: 1,
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    const row = screen.getByTestId("document-row-doc_b1");
    expect(row).toHaveTextContent("Análisis completado · 4 decisiones pendientes");
    expect(row).not.toHaveTextContent(/requiere revisión|pendiente de aprobación/i);
    expect(screen.queryByText(/pendiente de aprobación/i)).not.toBeInTheDocument();
  });

  it("shows an exhausted retryable analysis as a durable failure with a Retry action and stops polling (#712)", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_retry",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "processing",
          lifecycleStatus: "failed_retryable",
          statusDetail: "Automatic analysis did not complete after several attempts. Retry to try again.",
          retryable: true,
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByTestId("document-row-doc_retry")).toHaveTextContent("Análisis no completado");
    expect(
      screen.getByRole("button", { name: /reintentar el procesamiento de contract\.pdf/i }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Analysis progress for proj_real_001")).not.toBeInTheDocument();
  });

  it("labels legacy budget-blocked ERROR as Budget required, not generic Retry", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_error_budget",
          name: "Contract-1.9MB.pdf",
          type: "contract",
          fileSize: 1945469,
          uploadedAt: new Date("2026-11-18T11:38:00Z"),
          status: "error",
          lifecycleStatus: "error",
          statusDetail: "AI budget authorization required: no approved N4 spending cap is configured for this project/document. Retry will not work until the budget is configured.",
          retryable: false,
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    render(<ProjectDocumentsPage />);
    expect(screen.getByTestId("document-row-doc_error_budget")).toHaveTextContent("Bloqueado: falta configurar el tope de gasto de IA");
    expect(screen.getByLabelText("Errores")).toHaveTextContent("1");
    expect(screen.queryByRole("button", { name: /reintentar el procesamiento de contract-1\.9mb\.pdf/i })).not.toBeInTheDocument();
  });

  it("shows an N4 budget block as a blocked state without offering blind Retry", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_budget_blocked",
          name: "Large-contract.pdf",
          type: "contract",
          fileSize: 1900000,
          uploadedAt: new Date("2026-11-18T11:38:00Z"),
          status: "processing",
          lifecycleStatus: "failed_retryable",
          statusDetail: "AI budget authorization required: no approved N4 spending cap is configured for this project/document. Retry will not work until the budget is configured.",
          retryable: false,
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    render(<ProjectDocumentsPage />);
    expect(screen.getByTestId("document-row-doc_budget_blocked")).toHaveTextContent("Bloqueado: falta configurar el tope de gasto de IA");
    expect(screen.getByTestId("document-row-doc_budget_blocked")).toHaveTextContent("Sin tope aprobado no se analiza nada");
    expect(screen.getByLabelText("Errores")).toHaveTextContent("1");
    expect(screen.queryByRole("button", { name: /reintentar el procesamiento de large-contract\.pdf/i })).not.toBeInTheDocument();
  });

  it("shows a rejected document as a durable needs-changes state without a retry action (#712)", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_rejected",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "error",
          lifecycleStatus: "needs_changes",
          statusDetail: "A reviewer requested changes. Upload a corrected version to continue.",
          retryable: false,
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByTestId("document-row-doc_rejected")).toHaveTextContent("Requiere cambios");
    expect(
      screen.queryByRole("button", { name: /reintentar el procesamiento de contract\.pdf/i }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("Analysis progress for proj_real_001")).not.toBeInTheDocument();
  });

  it("offers retry only where it did before: not for documents the backend is already processing", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        // Stored "queued": lifecycle says uploaded, polling says processing -> no retry (would duplicate work).
        { id: "doc_queued", name: "Queued.pdf", type: "contract", fileSize: 1, status: "processing", lifecycleStatus: "uploaded" },
        { id: "doc_uploaded", name: "Uploaded.pdf", type: "contract", fileSize: 1, status: "queued", lifecycleStatus: "uploaded" },
        { id: "doc_error", name: "Failed.pdf", type: "contract", fileSize: 1, status: "error", lifecycleStatus: "error" },
        { id: "doc_pending", name: "Pending.pdf", type: "contract", fileSize: 1, status: "processing", lifecycleStatus: "analysis_pending" },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.queryByRole("button", { name: "Reintentar el procesamiento de Queued.pdf" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reintentar el procesamiento de Uploaded.pdf" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reintentar el procesamiento de Failed.pdf" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reintentar el procesamiento de Pending.pdf" })).not.toBeInTheDocument();
  });

  it("links each document row to the project evidence view with the selected document id", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_real_001",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "parsed",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByRole("link", { name: /contract\.pdf/i })).toHaveAttribute(
      "href",
      "/projects/proj_real_001/evidence?documentId=doc_real_001",
    );
  });

  it("does not turn an unavailable document list into a false empty project", async () => {
    const refetch = vi.fn().mockResolvedValue(undefined);
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      hasData: false,
      loading: false,
      error: new Error("Internal document source unavailable"),
      refetch,
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByRole("alert")).toHaveTextContent("No se pudieron cargar los documentos");
    expect(screen.queryByText(/Internal document source unavailable/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Aún no has subido documentos/)).not.toBeInTheDocument();
    expect(screen.queryByText(/0 documentos en total/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Subir documento" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Volver a cargar los documentos" }));
    await waitFor(() => expect(refetch).toHaveBeenCalledTimes(1));
    expect(apiClientPostMock).not.toHaveBeenCalled();
  });

  it("keeps an already-read empty list, and the open upload dialog, when a refresh fails", async () => {
    const refetch = vi.fn().mockResolvedValue(undefined);
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      hasData: true,
      loading: false,
      error: new Error("Internal document source unavailable"),
      refetch,
    });

    render(<ProjectDocumentsPage />);

    // La lista se leyó vacía: se puede subir, y el diálogo está abierto con su contenido.
    fireEvent.click(screen.getByRole("button", { name: /subir documento/i }));
    expect(screen.getByRole("dialog", { name: /subir documentos/i })).toBeInTheDocument();
    expect(screen.getByText("Upload Dropzone")).toBeInTheDocument();

    // Con el diálogo abierto el resto de la página queda fuera del árbol accesible, así que
    // se busca por texto: lo que importa es que la página sigue montada y avisa de lectura previa.
    const retry = screen.getByText("Volver a cargar los documentos").closest("button");
    expect(retry).not.toBeNull();
    fireEvent.click(retry!);
    await waitFor(() => expect(refetch).toHaveBeenCalledTimes(1));

    expect(screen.getByTestId("documents-page")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: /subir documentos/i })).toBeInTheDocument();
    expect(screen.getByText("Upload Dropzone")).toBeInTheDocument();
    expect(screen.getByText(/Se muestra la última lista disponible/)).toBeInTheDocument();
    expect(screen.queryByText(/Internal document source unavailable/)).not.toBeInTheDocument();
  });

  it("announces the initial read without displaying zero counts or upload actions", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: true,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByRole("status")).toHaveTextContent("Cargando documentos...");
    expect(screen.queryByText(/0 documentos en total/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Subir documento" })).not.toBeInTheDocument();
  });

  it("labels cached documents as a previous read when an update fails", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [{ id: "doc_synthetic", name: "Demo-EPC.pdf", type: "contract", status: "parsed", fileSize: 1 }],
      hasData: true,
      loading: false,
      error: new Error("Internal document source unavailable"),
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByRole("alert")).toHaveTextContent("Se muestra la última lista disponible");
    expect(screen.getByRole("link", { name: "Demo-EPC.pdf" })).toBeInTheDocument();
    expect(screen.queryByText(/Internal document source unavailable/)).not.toBeInTheDocument();
  });

  it("still shows the upload next step when a successful read returns an empty project", () => {
    useProjectDocumentsMock.mockReturnValue({ documents: [], loading: false, error: null, refetch: vi.fn() });
    render(<ProjectDocumentsPage />);
    expect(screen.getByText(/Aún no has subido documentos/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Subir documento" })).toBeInTheDocument();
  });

  it("navigates back to the project overview", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: /volver al proyecto/i }));

    expect(pushMock).toHaveBeenCalledWith("/projects/proj_real_001");
  });

  it("opens the upload dialog and refetches after a completed upload", async () => {
    const refetch = vi.fn();
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: false,
      error: null,
      refetch,
    });

    render(<ProjectDocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: /subir documento/i }));
    const uploadDialog = screen.getByRole("dialog", { name: /subir documentos/i });
    expect(uploadDialog).toHaveClass("bg-card");
    expect(uploadDialog).toHaveClass("text-card-foreground");
    expect(uploadDialog).toHaveClass("shadow-2xl");
    expect(screen.getByTestId("documents-upload-dialog-shell")).toHaveClass("gap-5");
    expect(
      screen.getByText(/elige el tipo de cada archivo antes de subirlo: contrato, presupuesto, cronograma o especificación/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/pdf, docx, xlsx, bc3/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /finish upload/i }));

    await waitFor(() => expect(refetch).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.queryByText("Subir documentos")).not.toBeInTheDocument(),
    );
  });

  it("refreshes on partial upload without closing the dialog or losing remaining files", async () => {
    const refetch = vi.fn();
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: false,
      error: null,
      refetch,
    });

    render(<ProjectDocumentsPage />);
    fireEvent.click(screen.getByRole("button", { name: /subir documento/i }));
    expect(screen.getByRole("dialog", { name: /subir documentos/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /partial upload accepted/i }));
    await waitFor(() => expect(refetch).toHaveBeenCalledTimes(1));
    expect(screen.getByRole("dialog", { name: /subir documentos/i })).toBeInTheDocument();
    expect(screen.getByText("Upload Dropzone")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /finish upload/i }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: /subir documentos/i })).not.toBeInTheDocument(),
    );
    expect(refetch).toHaveBeenCalledTimes(2);
  });

  it("opens upload with the checklist-selected document type", async () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_contract_001",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "parsed",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: /subir presupuesto/i }));

    expect(screen.getByRole("dialog", { name: /subir documentos/i })).toBeInTheDocument();
    expect(screen.getByText("Default upload type: budget")).toBeInTheDocument();
  });

  it("opens the delete confirmation dialog for a selected document", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_real_001",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "parsed",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: /eliminar contract\.pdf/i }));

    const deleteDialog = screen.getByRole("dialog", { name: /eliminar documento/i });
    expect(deleteDialog).toHaveClass("bg-card");
    expect(deleteDialog).toHaveClass("shadow-2xl");
    expect(
      screen.getByText(/¿seguro que quieres eliminar «Contract\.pdf»\?/i),
    ).toBeInTheDocument();
  });

  it("closes the delete confirmation dialog without deleting when cancel is pressed", async () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_real_001",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "parsed",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: /eliminar contract\.pdf/i }));
    fireEvent.click(screen.getByRole("button", { name: /cancelar/i }));

    await waitFor(() =>
      expect(screen.queryByText("Eliminar documento")).not.toBeInTheDocument(),
    );
    expect(mutateAsyncMock).not.toHaveBeenCalled();
  });

  it("deletes the document and refetches the list after confirmation", async () => {
    const refetch = vi.fn();
    mutateAsyncMock.mockResolvedValueOnce(undefined);
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_real_001",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "parsed",
        },
      ],
      loading: false,
      error: null,
      refetch,
    });

    render(<ProjectDocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: /eliminar contract\.pdf/i }));
    fireEvent.click(screen.getByRole("button", { name: /^eliminar$/i }));

    await waitFor(() =>
      expect(mutateAsyncMock).toHaveBeenCalledWith({ documentId: "doc_real_001" }),
    );
    await waitFor(() => expect(refetch).toHaveBeenCalledTimes(1));
  });

  it("keeps the delete dialog open and skips refetch when deletion fails", async () => {
    const refetch = vi.fn();
    mutateAsyncMock.mockRejectedValueOnce(new Error("Delete failed"));
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_real_001",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "parsed",
        },
      ],
      loading: false,
      error: null,
      refetch,
    });

    render(<ProjectDocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: /eliminar contract\.pdf/i }));
    fireEvent.click(screen.getByRole("button", { name: /^eliminar$/i }));

    await waitFor(() =>
      expect(mutateAsyncMock).toHaveBeenCalledWith({ documentId: "doc_real_001" }),
    );
    expect(screen.getByText("Eliminar documento")).toBeInTheDocument();
    expect(refetch).not.toHaveBeenCalled();
    expect(showToastMock).toHaveBeenCalledWith("Delete failed");
  });

  it("separates filter controls from the results count to avoid dropdown overlap", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_real_001",
          name: "Contract.pdf",
          type: "contract",
          fileSize: 2048,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "parsed",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByTestId("documents-filter-toolbar")).toHaveClass("flex-wrap");
    expect(screen.getByTestId("documents-results-summary")).toHaveTextContent(
      "Mostrando 1 de 1 documentos",
    );
    expect(screen.getByTestId("documents-results-summary")).toHaveClass("border-t");
  });

  it("retries processing through the authenticated API client", async () => {
    const refetch = vi.fn();
    apiClientPostMock.mockResolvedValueOnce({ status: 202 });
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_error_001",
          name: "Budget.xlsx",
          type: "budget",
          fileSize: 1024,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "error",
        },
      ],
      loading: false,
      error: null,
      refetch,
    });

    render(<ProjectDocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: /reintentar el procesamiento de budget\.xlsx/i }));

    await waitFor(() =>
      expect(apiClientPostMock).toHaveBeenCalledWith(
        "/projects/proj_real_001/documents/doc_error_001/reprocess",
      ),
    );
    await waitFor(() => expect(refetch).toHaveBeenCalledTimes(1));
  });

  it("shows a visible toast when retry processing fails", async () => {
    apiClientPostMock.mockRejectedValueOnce({
      response: { data: { detail: "worker unavailable" } },
    });
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_error_001",
          name: "Budget.xlsx",
          type: "budget",
          fileSize: 1024,
          uploadedAt: new Date("2026-03-18T09:00:00Z"),
          status: "error",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: /reintentar el procesamiento de budget\.xlsx/i }));

    await waitFor(() => expect(showToastMock).toHaveBeenCalledWith(
      "No se pudo reintentar el procesamiento. Inténtalo más tarde.",
    ));
    expect(showToastMock).not.toHaveBeenCalledWith("worker unavailable");
  });

  it("shows a safe dated failure and suppresses retry when the new contract denies it", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [{
        id: "doc_budget_failure", name: "Presupuesto.xlsx", type: "budget",
        status: "error", lifecycleStatus: "error", retryable: true,
        statusDetail: "Traceback: synthetic private stack",
        processingFailure: {
          code: "N4_BUDGET_EXCEEDED", message: "Se ha alcanzado el tope de gasto de IA del proyecto. Un administrador del proyecto tiene que ampliarlo antes de volver a analizar.",
          failed_at: "2026-12-21T08:30:00Z", retryable: false,
        },
      }], loading: false, error: null, refetch: vi.fn(),
    });
    render(<ProjectDocumentsPage />);
    const notice = screen.getByTestId("document-processing-failure");
    expect(notice).toHaveTextContent("Límite de gasto de IA alcanzado");
    expect(notice).toHaveTextContent("Se ha alcanzado el tope de gasto de IA del proyecto. Un administrador del proyecto tiene que ampliarlo antes de volver a analizar.");
    expect(notice.querySelector("time")).toHaveAttribute("datetime", "2026-12-21T08:30:00Z");
    expect(screen.queryByText(/traceback/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /reintentar el procesamiento/i })).not.toBeInTheDocument();
  });

  it("uses the existing reprocess route for a retryable failure and refreshes on a conflict", async () => {
    apiClientPostMock.mockRejectedValueOnce({
      response: { status: 409, data: { detail: "Traceback: synthetic private stack" } },
    });
    const refetch = vi.fn();
    useProjectDocumentsMock.mockReturnValue({
      documents: [{
        id: "doc_timeout", name: "Contrato.pdf", type: "contract",
        status: "processing", lifecycleStatus: "failed_retryable", retryable: false,
        processingFailure: {
          code: "PROCESSING_TIME_LIMIT", message: "El procesamiento superó el tiempo máximo; puedes reintentarlo.",
          failed_at: null, retryable: true,
        },
      }], loading: false, error: null, refetch,
    });
    render(<ProjectDocumentsPage />);
    const notice = screen.getByTestId("document-processing-failure");
    expect(notice.querySelector("time")).toBeNull();
    const retry = screen.getByRole("button", { name: /reintentar el procesamiento de contrato/i });
    expect(retry).toHaveTextContent("Reintentar");
    fireEvent.click(retry);
    await waitFor(() => expect(refetch).toHaveBeenCalledOnce());
    expect(apiClientPostMock).toHaveBeenCalledWith("/projects/proj_real_001/documents/doc_timeout/reprocess");
    expect(showToastMock).toHaveBeenCalledWith("Este documento ya no admite el reintento. Revisa su estado.");
    expect(showToastMock).not.toHaveBeenCalledWith(expect.stringMatching(/traceback/i));
    await waitFor(() => expect(screen.queryByText("Procesando…")).not.toBeInTheDocument());
  });

  it("uses the acknowledged current retry status, not the ordinary Subido label", () => {
    const getState = (retryInProgress: boolean, status = "queued", lifecycleStatus = "uploaded") => ({
      documents: [{
        id: "retry_pending", name: "Contrato.pdf", type: "contract", status, lifecycleStatus,
        retryable: true, retryInProgress,
      }], loading: false, error: null, refetch: vi.fn(),
    });
    useProjectDocumentsMock.mockReturnValue(getState(true));
    const { rerender } = render(<ProjectDocumentsPage />);
    const row = screen.getByTestId("document-row-retry_pending");
    expect(within(row).getByTestId("document-status-badge")).toHaveTextContent("Procesando…");
    expect(within(row).getByTestId("document-status-detail")).toHaveTextContent("Aún no ha empezado");
    expect(within(row).queryByRole("button", { name: /reintentar/i })).not.toBeInTheDocument();
    useProjectDocumentsMock.mockReturnValue(getState(false, "parsed", "analyzed"));
    rerender(<ProjectDocumentsPage />);
    expect(within(row).getByTestId("document-status-badge")).toHaveTextContent("Analizado");
    expect(within(row).queryByText("Procesando…")).not.toBeInTheDocument();
  });

  it("never echoes an unknown technical detail from an older backend", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [{
        id: "legacy_error", name: "Contrato.pdf", type: "contract", status: "error",
        statusDetail: "Traceback: synthetic private stack", retryable: false,
      }], loading: false, error: null, refetch: vi.fn(),
    });
    render(<ProjectDocumentsPage />);
    expect(screen.getByTestId("document-status-detail")).toHaveTextContent("El procesamiento no se completó.");
    expect(screen.queryByText(/traceback/i)).not.toBeInTheDocument();
  });

  // PJ-01 G1: a revision of an existing document must be uploadable from the browser. The
  // backend (PATCH /documents/{id}/file) keeps the same logical document and appends an
  // immutable revision; the UI must not create a second document.
  const analyzedContract = {
    id: "doc_real_001",
    name: "Contract.pdf",
    type: "contract",
    fileSize: 1024,
    uploadedAt: new Date("2026-03-18T09:00:00Z"),
    status: "parsed",
    lifecycleStatus: "analyzed",
  };

  it("shows the stored CSV and its version action without false analysis progress", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [{
        ...analyzedContract, id: "doc-csv", name: "Plan.CSV", type: "schedule", extension: "csv",
        status: "stored_for_review", lifecycleStatus: "uploaded", retryable: false, retryInProgress: false,
        statusDetail: "Schedule source stored. Request review for this exact version.",
      }], loading: false, error: null, refetch: vi.fn(),
    });
    render(<ProjectDocumentsPage />);
    const row = within(screen.getByTestId("document-row-doc-csv"));
    expect(row.getByTestId("document-status-badge")).toHaveTextContent("Fuente guardada");
    const checklist = within(screen.getByRole("region", { name: "Documentos para evaluar la coherencia" }));
    expect(checklist.getByText("Fuente guardada")).toBeInTheDocument();
    expect(checklist.queryByText("En proceso")).not.toBeInTheDocument();
    expect(row.getByTestId("document-status-detail")).toHaveTextContent("Cronograma CSV guardado. Puedes pedir la validación de esta versión.");
    expect(row.getByTestId("document-request-trust")).toBeInTheDocument();
    expect(screen.queryByText("Analysis progress for proj_real_001")).not.toBeInTheDocument();
    expect(row.queryByRole("button", { name: /reintentar/i })).not.toBeInTheDocument();
  });

  it("offers a new-version upload on every document row", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [analyzedContract],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(
      screen.getByRole("button", { name: /subir una nueva versión de contract\.pdf/i }),
    ).toBeInTheDocument();
  });

  it("offers 'Request trust' only on Budget/Schedule rows and posts for the CURRENT revision (ADR-032)", async () => {
    const budget = { ...analyzedContract, id: "doc_budget_001", name: "Budget.xlsx", type: "budget" };
    useProjectDocumentsMock.mockReturnValue({
      documents: [analyzedContract, budget],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    apiClientGetMock.mockResolvedValueOnce({
      data: [
        { revision_id: "rev-old", is_current: false },
        { revision_id: "rev-current", is_current: true },
      ],
    });
    apiClientPostMock.mockResolvedValueOnce({ status: 201, data: {} });

    render(<ProjectDocumentsPage />);

    expect(
      screen.queryByRole("button", { name: /pedir validación del documento contract\.pdf/i }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /pedir validación del documento budget\.xlsx/i }));
    const dialog = await screen.findByRole("dialog", { name: /pedir validación del documento budget\.xlsx/i });
    expect(within(dialog).getByText(/no aprueba costes, fechas, una línea base del wbs/i)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByTestId("document-request-trust-confirm"));

    await waitFor(() => expect(apiClientPostMock).toHaveBeenCalledTimes(1));
    const [url, body] = apiClientPostMock.mock.calls[0] as [string, Record<string, string>];
    expect(apiClientGetMock).toHaveBeenCalledWith("/documents/doc_budget_001/revisions");
    expect(url).toBe("/documents/doc_budget_001/revisions/rev-current/trust-candidate");
    expect(body.idempotency_key).toBe("ui-trust-request-rev-current");
    await waitFor(() => expect(pushMock).toHaveBeenCalledWith("/projects/proj_real_001/review"));
  });

  it("offers 'Re-extract rows' only on authorized XLSX budgets and shows units_after / added_locators", async () => {
    const budget = { ...analyzedContract, id: "doc_budget_001", name: "03_Presupuesto_EPC.xlsx", type: "budget" };
    useProjectDocumentsMock.mockReturnValue({
      documents: [analyzedContract, budget],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    apiClientGetMock.mockResolvedValueOnce({
      data: [{ revision_id: "rev-current", is_current: true, blob_hash: "hash-current" }],
    });
    apiClientPostMock.mockResolvedValueOnce({
      data: {
        document_id: "doc_budget_001",
        revision_id: "rev-current",
        blob_hash: "hash-current",
        units_before: 3,
        units_after: 4,
        changed: true,
        added_locators: ["Budget!5"],
        removed_locators: [],
      },
    });

    render(<ProjectDocumentsPage />);

    expect(
      screen.queryByRole("button", { name: /actualizar partidas del excel de contract\.pdf/i }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /actualizar partidas del excel de 03_presupuesto_epc\.xlsx/i }));
    const dialog = await screen.findByTestId("document-reextract-dialog");
    fireEvent.click(within(dialog).getByTestId("document-reextract-confirm"));

    const result = await within(dialog).findByTestId("document-reextract-result");
    expect(result).toHaveTextContent("Budget!5");
    expect(result).toHaveTextContent("4");
    const [url, body, config] = apiClientPostMock.mock.calls[0] as [string, null, { params: Record<string, string> }];
    expect(url).toBe("/projects/proj_real_001/documents/doc_budget_001/reextract-source-units");
    expect(body).toBeNull();
    expect(config.params).toEqual({ expected_revision_id: "rev-current", expected_blob_hash: "hash-current" });
  });

  it("hides document actions without document-management permission", () => {
    hasPermissionMock.mockReturnValue(false);
    const budget = { ...analyzedContract, id: "doc_budget_001", name: "03_Presupuesto_EPC.xlsx", type: "budget" };
    useProjectDocumentsMock.mockReturnValue({ documents: [budget], loading: false, error: null, refetch: vi.fn() });

    render(<ProjectDocumentsPage />);

    expect(screen.queryByTestId("document-reextract-source")).not.toBeInTheDocument();
    expect(screen.queryByTestId("document-request-trust")).not.toBeInTheDocument();
  });

  it("surfaces a refused trust request without navigating", async () => {
    const schedule = { ...analyzedContract, id: "doc_sched_001", name: "Plan.xlsx", type: "schedule" };
    useProjectDocumentsMock.mockReturnValue({ documents: [schedule], loading: false, error: null, refetch: vi.fn() });
    apiClientGetMock.mockResolvedValueOnce({ data: [{ revision_id: "rev-1", is_current: true }] });
    apiClientPostMock.mockRejectedValueOnce({
      isAxiosError: true,
      message: "409",
      response: { status: 409, data: { detail: { code: "stale_revision", message: "only the current immutable revision" } } },
    });

    render(<ProjectDocumentsPage />);
    fireEvent.click(screen.getByRole("button", { name: /pedir validación del documento plan\.xlsx/i }));
    fireEvent.click(await screen.findByTestId("document-request-trust-confirm"));

    await waitFor(() => expect(showToastMock).toHaveBeenCalled());
    expect(pushMock).not.toHaveBeenCalled();
  });

  it("uploads a new version of the same document, keeps history and refetches", async () => {
    const refetch = vi.fn();
    apiClientPatchMock.mockResolvedValueOnce({ status: 200, data: { id: "doc_real_001", version: 2 } });
    useProjectDocumentsMock.mockReturnValue({
      documents: [analyzedContract],
      loading: false,
      error: null,
      refetch,
    });

    render(<ProjectDocumentsPage />);
    fireEvent.click(screen.getByRole("button", { name: /subir una nueva versión de contract\.pdf/i }));

    const dialog = await screen.findByRole("dialog", { name: /subir una nueva versión de contract\.pdf/i });
    expect(within(dialog).getByText(/las versiones anteriores se conservan/i)).toBeInTheDocument();
    const submit = within(dialog).getByRole("button", { name: /^subir nueva versión$/i });
    expect(submit).toBeDisabled();

    const file = new File(["%PDF revision B"], "contract-b.pdf", { type: "application/pdf" });
    fireEvent.change(within(dialog).getByLabelText(/archivo de la nueva versión/i), { target: { files: [file] } });
    expect(submit).toBeEnabled();
    fireEvent.click(submit);

    await waitFor(() => expect(apiClientPatchMock).toHaveBeenCalledTimes(1));
    const [url, body] = apiClientPatchMock.mock.calls[0] as [string, FormData];
    expect(url).toBe("/documents/doc_real_001/file");
    expect(body).toBeInstanceOf(FormData);
    expect(body.get("file")).toBe(file);
    expect(apiClientPostMock).not.toHaveBeenCalled();
    await waitFor(() => expect(refetch).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: /subir una nueva versión de contract\.pdf/i }),
      ).not.toBeInTheDocument(),
    );
  });

  it("keeps the new-version dialog open and shows the backend reason when the upload fails", async () => {
    const refetch = vi.fn();
    apiClientPatchMock.mockRejectedValueOnce({
      response: { data: { detail: "budget/schedule require .xlsx/.bc3" } },
    });
    useProjectDocumentsMock.mockReturnValue({
      documents: [analyzedContract],
      loading: false,
      error: null,
      refetch,
    });

    render(<ProjectDocumentsPage />);
    fireEvent.click(screen.getByRole("button", { name: /subir una nueva versión de contract\.pdf/i }));
    const dialog = await screen.findByRole("dialog", { name: /subir una nueva versión de contract\.pdf/i });
    fireEvent.change(within(dialog).getByLabelText(/archivo de la nueva versión/i), {
      target: { files: [new File(["x"], "contract-b.docx")] },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: /^subir nueva versión$/i }));

    await waitFor(() => expect(showToastMock).toHaveBeenCalledWith("budget/schedule require .xlsx/.bc3"));
    expect(screen.getByRole("dialog", { name: /subir una nueva versión de contract\.pdf/i })).toBeInTheDocument();
    expect(refetch).not.toHaveBeenCalled();
  });

  it("dice que no pudo leer la lista, no que no pudo subir, cuando la nueva versión se sube y el refresco falla", async () => {
    const refetch = vi.fn().mockRejectedValueOnce(new Error("network down"));
    apiClientPatchMock.mockResolvedValueOnce({ status: 200, data: { id: "doc_real_001", version: 2 } });
    useProjectDocumentsMock.mockReturnValue({
      documents: [analyzedContract],
      loading: false,
      error: null,
      refetch,
    });

    render(<ProjectDocumentsPage />);
    fireEvent.click(screen.getByRole("button", { name: /subir una nueva versión de contract\.pdf/i }));
    const dialog = await screen.findByRole("dialog", { name: /subir una nueva versión de contract\.pdf/i });
    const file = new File(["%PDF revision B"], "contract-b.pdf", { type: "application/pdf" });
    fireEvent.change(within(dialog).getByLabelText(/archivo de la nueva versión/i), { target: { files: [file] } });
    fireEvent.click(within(dialog).getByRole("button", { name: /^subir nueva versión$/i }));

    // El PATCH va al documento que ya existe y con el fichero elegido: la subida sí funcionó.
    await waitFor(() => expect(apiClientPatchMock).toHaveBeenCalledTimes(1));
    const [url, body] = apiClientPatchMock.mock.calls[0] as [string, FormData];
    expect(url).toBe("/documents/doc_real_001/file");
    expect(body).toBeInstanceOf(FormData);
    expect(body.get("file")).toBe(file);

    // Lo que falla es el GET de la lista. El aviso lo dice, y nunca afirma que la subida falló:
    // eso invitaría a repetirla y duplicaría la revisión.
    await waitFor(() => expect(refetch).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(showToastMock).toHaveBeenCalledWith(
        "La nueva versión se subió, pero no se pudo actualizar la lista. Recarga la página.",
      ),
    );
    expect(showToastMock).not.toHaveBeenCalledWith(expect.stringContaining("No se pudo subir la nueva versión"));
  });
});
