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
  }),
}));

vi.mock("@/hooks/useProjectDocuments", () => ({
  useProjectDocuments: (...args: unknown[]) => useProjectDocumentsMock(...args),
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

    expect(screen.getByText("Project: Atlas Ridge")).toBeInTheDocument();
    expect(
      screen.queryByText("Project: proj_real_001"),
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
      screen.getByText("No documents found for this project"),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Contract Amendment v2.pdf"),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Showing 0 of 0 documents")).toBeInTheDocument();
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

    fireEvent.change(screen.getByPlaceholderText("Search documents..."), {
      target: { value: "no-match" },
    });

    expect(
      screen.queryByText("No documents found for this project"),
    ).not.toBeInTheDocument();
    expect(screen.getByText("No documents match the current filters")).toBeInTheDocument();
    expect(screen.getByText("Showing 0 of 1 documents")).toBeInTheDocument();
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
    expect(screen.getByText("Showing 2 of 2 documents")).toBeInTheDocument();
    expect(
      screen.queryByText("No documents found for this project"),
    ).not.toBeInTheDocument();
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
      "Technical specification",
    );
    expect(screen.getByText("Showing 1 of 1 documents")).toBeInTheDocument();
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
    expect(fourthSlot).toHaveTextContent("Fourth project source");
    expect(fourthSlot).toHaveTextContent("coherence triplet");
    fireEvent.click(within(fourthSlot).getByRole("button", { name: /upload technical specification/i }));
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
      "In document register",
    );
    expect(within(fourthSlot).queryByRole("button", { name: /upload technical specification/i })).not.toBeInTheDocument();
    expect(screen.getByTestId("document-row-doc_technical_001")).toHaveTextContent("Processing");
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

    expect(screen.getByLabelText("Total Documents")).toHaveTextContent("3");
    // Without a lifecycle state, a parsed document is never presented as analyzed.
    expect(screen.getByLabelText("Analyzed")).toHaveTextContent("0");
    expect(screen.getByLabelText("Awaiting Analysis")).toHaveTextContent("1");
    expect(screen.getByLabelText("Uploaded Or Processing")).toHaveTextContent("2");
    expect(screen.getByLabelText("Errors")).toHaveTextContent("0");
    expect(screen.getByText("Showing 3 of 3 documents")).toBeInTheDocument();
    expect(screen.getByTestId("document-row-doc_real_001")).toHaveTextContent("Parsed");
    expect(screen.getByTestId("document-row-doc_real_001")).not.toHaveTextContent("Analyzed");
    expect(screen.getByTestId("document-row-doc_real_002")).toHaveTextContent("Processing");
    expect(screen.getByText("0 analyzed")).toBeInTheDocument();
  });

  it("labels each document by its lifecycle without conflating parsed, pending and analyzed", () => {
    const lifecycle = [
      ["doc_uploaded", "uploaded", "queued", "Uploaded"],
      ["doc_processing", "processing", "processing", "Processing"],
      ["doc_parsed", "parsed", "parsed", "Parsed"],
      ["doc_pending", "analysis_pending", "processing", "Analysis pending"],
      ["doc_analyzed", "analyzed", "parsed", "Analyzed"],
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
    expect(screen.getByTestId("document-row-doc_parsed")).not.toHaveTextContent("Analyzed");
    expect(screen.getByTestId("document-row-doc_pending")).not.toHaveTextContent("Analyzed");
    expect(screen.getByLabelText("Total Documents")).toHaveTextContent("6");
    expect(screen.getByLabelText("Analyzed")).toHaveTextContent("1");
    expect(screen.getByLabelText("Awaiting Analysis")).toHaveTextContent("2");
    expect(screen.getByLabelText("Uploaded Or Processing")).toHaveTextContent("2");
    expect(screen.getByLabelText("Errors")).toHaveTextContent("1");
    expect(screen.getByText("1 analyzed")).toBeInTheDocument();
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

    expect(screen.getByTestId("document-row-doc_review")).toHaveTextContent("Review required");
    expect(
      screen.getByText("Analysis completed and is waiting for a human review decision."),
    ).toBeInTheDocument();
    // Never "Analysis has not started" -- analysis ran and is paused on a human.
    expect(screen.getByTestId("document-row-doc_review")).not.toHaveTextContent(/not started/i);
    expect(
      screen.queryByRole("button", { name: /retry processing contract\.pdf/i }),
    ).not.toBeInTheDocument();
    const reviewLink = screen.getByRole("link", { name: /review contract\.pdf/i });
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

    const reviewLink = screen.getByRole("link", { name: /open review queue for contract\.pdf/i });
    expect(reviewLink).toHaveAttribute("href", "/projects/proj_real_001/review");
    expect(reviewLink).toHaveTextContent("Review (2)");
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

    expect(screen.getByTestId("document-row-doc_retry")).toHaveTextContent("Retry needed");
    expect(
      screen.getByRole("button", { name: /retry processing contract\.pdf/i }),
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
          analysisBlockerCode: "N4_BUDGET_NOT_CONFIGURED",
          retryable: false,
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    render(<ProjectDocumentsPage />);
    expect(screen.getByTestId("document-row-doc_error_budget")).toHaveTextContent("Budget required");
    expect(screen.getByLabelText("Errors")).toHaveTextContent("1");
    expect(screen.queryByRole("button", { name: /retry processing contract-1\.9mb\.pdf/i })).not.toBeInTheDocument();
  });

  it("shows an N4 budget block as Budget required without offering blind Retry", () => {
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
          analysisBlockerCode: "N4_BUDGET_NOT_CONFIGURED",
          retryable: false,
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    render(<ProjectDocumentsPage />);
    expect(screen.getByTestId("document-row-doc_budget_blocked")).toHaveTextContent("Budget required");
    expect(screen.getByTestId("document-row-doc_budget_blocked")).toHaveTextContent("AI budget authorization required");
    expect(screen.getByLabelText("Errors")).toHaveTextContent("1");
    expect(screen.queryByRole("button", { name: /retry processing large-contract\.pdf/i })).not.toBeInTheDocument();
  });

  it("VS-1 R-01: derives the N4 partial badge and read-only link from the typed code, not the copy", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_n4_partial",
          name: "Contrato.pdf",
          type: "contract",
          fileSize: 1000,
          uploadedAt: new Date("2026-11-20T09:00:00Z"),
          status: "failed_retryable",
          lifecycleStatus: "failed_retryable",
          // Localised/changed copy must not change behaviour.
          statusDetail: "Resultados parciales de N4 disponibles, no aprobados.",
          analysisBlockerCode: "N4_PARTIAL_RESULTS",
          retryable: false,
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    render(<ProjectDocumentsPage />);
    const row = screen.getByTestId("document-row-doc_n4_partial");
    expect(row).toHaveTextContent("Partial N4 results");
    expect(screen.getByTestId("document-n4-readonly-cta")).toHaveAttribute(
      "href", expect.stringContaining("/documents/doc_n4_partial/n4-findings"),
    );
    expect(screen.queryByRole("button", { name: /retry processing contrato\.pdf/i })).not.toBeInTheDocument();
  });

  it("VS-1 R-01: status text alone, without the typed code, never opens the N4 panel", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc_text_only",
          name: "Legacy.pdf",
          type: "contract",
          fileSize: 1000,
          uploadedAt: new Date("2026-11-20T09:00:00Z"),
          status: "failed_retryable",
          lifecycleStatus: "failed_retryable",
          statusDetail: "Partial N4 findings are available but not approved.",
          retryable: false,
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    render(<ProjectDocumentsPage />);
    expect(screen.queryByTestId("document-n4-readonly-cta")).not.toBeInTheDocument();
    expect(screen.getByTestId("document-row-doc_text_only")).not.toHaveTextContent("Partial N4 results");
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

    expect(screen.getByTestId("document-row-doc_rejected")).toHaveTextContent("Needs changes");
    expect(
      screen.queryByRole("button", { name: /retry processing contract\.pdf/i }),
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

    expect(screen.queryByRole("button", { name: "Retry processing Queued.pdf" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry processing Uploaded.pdf" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry processing Failed.pdf" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry processing Pending.pdf" })).not.toBeInTheDocument();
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

  it("shows the backend error state when documents fail to load", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: false,
      error: new Error("boom"),
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(
      screen.getByText("Failed to load documents: boom"),
    ).toBeInTheDocument();
  });

  it("shows the loading state while documents are being fetched", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: true,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(screen.getByText("Loading documents...")).toBeInTheDocument();
  });

  it("navigates back to the project overview", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    fireEvent.click(screen.getByRole("button", { name: /back to project/i }));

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

    fireEvent.click(screen.getByRole("button", { name: /upload document/i }));
    const uploadDialog = screen.getByRole("dialog", { name: /upload documents/i });
    expect(uploadDialog).toHaveClass("bg-card");
    expect(uploadDialog).toHaveClass("text-card-foreground");
    expect(uploadDialog).toHaveClass("shadow-2xl");
    expect(screen.getByTestId("documents-upload-dialog-shell")).toHaveClass("gap-5");
    expect(
      screen.getByText(/choose each file role before upload: contract, budget, schedule, or specification/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/pdf, docx, xlsx, bc3/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /finish upload/i }));

    await waitFor(() => expect(refetch).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.queryByText("Upload Documents")).not.toBeInTheDocument(),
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
    fireEvent.click(screen.getByRole("button", { name: /upload document/i }));
    expect(screen.getByRole("dialog", { name: /upload documents/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /partial upload accepted/i }));
    await waitFor(() => expect(refetch).toHaveBeenCalledTimes(1));
    expect(screen.getByRole("dialog", { name: /upload documents/i })).toBeInTheDocument();
    expect(screen.getByText("Upload Dropzone")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /finish upload/i }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: /upload documents/i })).not.toBeInTheDocument(),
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

    fireEvent.click(screen.getByRole("button", { name: /upload budget/i }));

    expect(screen.getByRole("dialog", { name: /upload documents/i })).toBeInTheDocument();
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

    fireEvent.click(screen.getByRole("button", { name: /delete contract\.pdf/i }));

    const deleteDialog = screen.getByRole("dialog", { name: /delete document/i });
    expect(deleteDialog).toHaveClass("bg-card");
    expect(deleteDialog).toHaveClass("shadow-2xl");
    expect(
      screen.getByText(/are you sure you want to delete "Contract\.pdf"\?/i),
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

    fireEvent.click(screen.getByRole("button", { name: /delete contract\.pdf/i }));
    fireEvent.click(screen.getByRole("button", { name: /cancel/i }));

    await waitFor(() =>
      expect(screen.queryByText("Delete Document")).not.toBeInTheDocument(),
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

    fireEvent.click(screen.getByRole("button", { name: /delete contract\.pdf/i }));
    fireEvent.click(screen.getByRole("button", { name: /^delete$/i }));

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

    fireEvent.click(screen.getByRole("button", { name: /delete contract\.pdf/i }));
    fireEvent.click(screen.getByRole("button", { name: /^delete$/i }));

    await waitFor(() =>
      expect(mutateAsyncMock).toHaveBeenCalledWith({ documentId: "doc_real_001" }),
    );
    expect(screen.getByText("Delete Document")).toBeInTheDocument();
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
      "Showing 1 of 1 documents",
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

    fireEvent.click(screen.getByRole("button", { name: /retry processing budget\.xlsx/i }));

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

    fireEvent.click(screen.getByRole("button", { name: /retry processing budget\.xlsx/i }));

    await waitFor(() => expect(showToastMock).toHaveBeenCalledWith("worker unavailable"));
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

  it("offers a new-version upload on every document row", () => {
    useProjectDocumentsMock.mockReturnValue({
      documents: [analyzedContract],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<ProjectDocumentsPage />);

    expect(
      screen.getByRole("button", { name: /upload new version of contract\.pdf/i }),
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
      screen.queryByRole("button", { name: /request trust approval for contract\.pdf/i }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /request trust approval for budget\.xlsx/i }));
    const dialog = await screen.findByRole("dialog", { name: /request trust approval for budget\.xlsx/i });
    expect(within(dialog).getByText(/does not approve costs, dates, a wbs baseline/i)).toBeInTheDocument();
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
      screen.queryByRole("button", { name: /re-extract source rows of contract\.pdf/i }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /re-extract source rows of 03_presupuesto_epc\.xlsx/i }));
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

  it("hides 'Re-extract rows' from users without document-management permission", () => {
    hasPermissionMock.mockReturnValue(false);
    const budget = { ...analyzedContract, id: "doc_budget_001", name: "03_Presupuesto_EPC.xlsx", type: "budget" };
    useProjectDocumentsMock.mockReturnValue({ documents: [budget], loading: false, error: null, refetch: vi.fn() });

    render(<ProjectDocumentsPage />);

    expect(screen.queryByTestId("document-reextract-source")).not.toBeInTheDocument();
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
    fireEvent.click(screen.getByRole("button", { name: /request trust approval for plan\.xlsx/i }));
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
    fireEvent.click(screen.getByRole("button", { name: /upload new version of contract\.pdf/i }));

    const dialog = await screen.findByRole("dialog", { name: /upload a new version of contract\.pdf/i });
    expect(within(dialog).getByText(/previous versions are kept/i)).toBeInTheDocument();
    const submit = within(dialog).getByRole("button", { name: /^upload new version$/i });
    expect(submit).toBeDisabled();

    const file = new File(["%PDF revision B"], "contract-b.pdf", { type: "application/pdf" });
    fireEvent.change(within(dialog).getByLabelText(/new version file/i), { target: { files: [file] } });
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
        screen.queryByRole("dialog", { name: /upload a new version of contract\.pdf/i }),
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
    fireEvent.click(screen.getByRole("button", { name: /upload new version of contract\.pdf/i }));
    const dialog = await screen.findByRole("dialog", { name: /upload a new version of contract\.pdf/i });
    fireEvent.change(within(dialog).getByLabelText(/new version file/i), {
      target: { files: [new File(["x"], "contract-b.docx")] },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: /^upload new version$/i }));

    await waitFor(() => expect(showToastMock).toHaveBeenCalledWith("budget/schedule require .xlsx/.bc3"));
    expect(screen.getByRole("dialog", { name: /upload a new version of contract\.pdf/i })).toBeInTheDocument();
    expect(refetch).not.toHaveBeenCalled();
  });
});
