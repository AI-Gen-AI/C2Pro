import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@/src/tests/test-utils";

const useSearchParamsMock = vi.fn();
const useProjectDocumentsMock = vi.fn();
const useProjectMock = vi.fn();
const useDocumentEntitiesMock = vi.fn();
const useDocumentAlertsMock = vi.fn();
const useDocumentHistoryMock = vi.fn();
const useDocumentRelationshipExplanationMock = vi.fn();
const useDocumentDetailMock = vi.fn();
const reviewApprovalMutateAsyncMock = vi.fn();
const reviewAlertMutateAsyncMock = vi.fn();
const resolveAlertMutateAsyncMock = vi.fn();

const useRequestedQuoteMock = vi.fn();
const useDeadlineEvidenceMock = vi.fn();

vi.mock("@/lib/alerts/deadline-evidence", () => ({
  useDeadlineEvidence: (...args: unknown[]) => useDeadlineEvidenceMock(...args),
}));

vi.mock("@/lib/pilot-review/use-requested-quote", () => ({
  useRequestedQuote: (...args: unknown[]) => useRequestedQuoteMock(...args),
  QUOTE_UNAVAILABLE_MESSAGE: "Cita no disponible para esta versión del documento",
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "proj-1" }),
  useSearchParams: () => useSearchParamsMock(),
}));

vi.mock("@clerk/nextjs", () => ({
  useUser: () => ({
    isLoaded: true,
    user: {
      id: "user_123",
      primaryEmailAddress: { emailAddress: "jane@acme.com" },
    },
  }),
}));

vi.mock("@/hooks/useProjectDocuments", () => ({
  useProjectDocuments: (...args: unknown[]) => useProjectDocumentsMock(...args),
}));

vi.mock("@/hooks/useProject", () => ({
  useProject: (...args: unknown[]) => useProjectMock(...args),
}));

vi.mock("@/hooks/useDocumentEntities", () => ({
  useDocumentEntities: (...args: unknown[]) => useDocumentEntitiesMock(...args),
}));

vi.mock("@/hooks/useDocumentAlerts", () => ({
  useDocumentAlerts: (...args: unknown[]) => useDocumentAlertsMock(...args),
}));

vi.mock("@/hooks/useDocumentHistory", () => ({
  useDocumentHistory: (...args: unknown[]) => useDocumentHistoryMock(...args),
}));

vi.mock("@/hooks/useDocumentRelationshipExplanation", () => ({
  useDocumentRelationshipExplanation: (...args: unknown[]) =>
    useDocumentRelationshipExplanationMock(...args),
}));

vi.mock("@/lib/api/generated/documents/documents", () => ({
  useGetDocumentEndpointApiV1DocumentsDocumentIdGet: (...args: unknown[]) =>
    useDocumentDetailMock(...args),
}));

// The revision inspector has independent hook/authority tests; keep this
// existing canonical-graph test focused on its trusted-current projection.
vi.mock("@/components/features/evidence/StructuredSourceRowPanel", () => ({
  StructuredSourceRowPanel: (props: { documentId: string; revisionId: string; locator: string; expectedBlobHash?: string | null }) => (
    <div
      data-testid="structured-source-row-mock"
      data-document={props.documentId}
      data-revision={props.revisionId}
      data-locator={props.locator}
      data-hash={props.expectedBlobHash ?? ""}
    />
  ),
}));

vi.mock("@/components/features/evidence/EvidenceRevisionHistoryPanel", () => ({
  EvidenceRevisionHistoryPanel: () => null,
}));

vi.mock("@/lib/api/generated/approvals/approvals", () => ({
  useReviewResourceApiV1ApprovalsResourceTypeResourceIdPatch: () => ({
    mutateAsync: (...args: unknown[]) => reviewApprovalMutateAsyncMock(...args),
  }),
}));

vi.mock("@/lib/api/generated/alerts/alerts", () => ({
  useReviewAlertApiV1AlertsAlertIdReviewPost: () => ({
    mutateAsync: (...args: unknown[]) => reviewAlertMutateAsyncMock(...args),
  }),
  useResolveAlertApiV1AlertsAlertIdResolvePost: () => ({
    mutateAsync: (...args: unknown[]) => resolveAlertMutateAsyncMock(...args),
  }),
}));

vi.mock("@/components/features/evidence/LazyPdfEvidenceViewer", () => ({
  LazyPdfEvidenceViewer: ({
    fileUrl,
    highlights,
    activeHighlightId,
    onHighlightClick,
    quote,
  }: {
    fileUrl: string;
    highlights: Array<{
      id: string;
      clauseId: string;
      page: number;
      text: string;
    }>;
    activeHighlightId: string | null;
    onHighlightClick: (id: string) => void;
    quote?: {page: number | null; text: string} | null;
  }) => (
    <div>
      <div data-testid="viewer-file-url">{fileUrl}</div>
      {quote ? <output aria-label="Cita mostrada">{quote.page}: {quote.text}</output> : null}
      <div data-testid="viewer-active-highlight">
        {activeHighlightId ?? "none"}
      </div>
      <div data-testid="viewer-highlight-ids">
        {highlights.map((item) => item.id).join(",")}
      </div>
      {highlights.map((item) => (
        <button
          key={item.id}
          type="button"
          onClick={() => onHighlightClick(item.id)}
        >
          Viewer Highlight {item.text}
        </button>
      ))}
      <button
        type="button"
        onClick={() => onHighlightClick(highlights[0]?.id ?? "")}
      >
        Trigger Viewer Highlight
      </button>
    </div>
  ),
}));

vi.mock("@/components/evidence", () => ({
  EntityValidationList: ({
    entities,
    onEntityClick,
    activeEntityId,
    onApprove,
    onReject,
  }: {
    entities: Array<{ id: string; text: string }>;
    onEntityClick?: (entity: { id: string; text: string }) => void;
    activeEntityId?: string | null;
    onApprove: (entityId: string, note?: string) => void | Promise<void>;
    onReject: (entityId: string, reason: string) => void | Promise<void>;
  }) => {
    const [decisionFailure, setDecisionFailure] = useState("");
    const attempt = async (run: () => void | Promise<void>) => {
      try {
        await run();
        setDecisionFailure("");
      } catch (error) {
        setDecisionFailure((error as Error).message);
      }
    };
    return (
      <div>
        <div data-testid="active-entity-id">{activeEntityId ?? "none"}</div>
        <div data-testid="mock-decision-failure">{decisionFailure}</div>
        {entities.map((entity) => (
          <div key={entity.id}>
            <button type="button" onClick={() => onEntityClick?.(entity)}>
              Entity {entity.id}
            </button>
            <button type="button" onClick={() => void attempt(() => onApprove(entity.id, "note"))}>
              Approve Entity {entity.id}
            </button>
            <button type="button" onClick={() => void attempt(() => onReject(entity.id, "bad data"))}>
              Reject Entity {entity.id}
            </button>
          </div>
        ))}
      </div>
    );
  },
}));

vi.mock("@/components/ui/tabs", () => ({
  Tabs: ({ children }: { children: any }) => <div>{children}</div>,
  TabsList: ({ children }: { children: any }) => <div>{children}</div>,
  TabsTrigger: ({ children }: { children: any }) => (
    <button type="button">{children}</button>
  ),
  TabsContent: ({ children }: { children: any }) => <div>{children}</div>,
}));

vi.mock("@/components/ui/dropdown-menu", () => ({
  DropdownMenu: ({ children }: { children: any }) => <div>{children}</div>,
  DropdownMenuTrigger: ({ children }: { children: any }) => <div>{children}</div>,
  DropdownMenuContent: ({ children }: { children: any }) => <div>{children}</div>,
  DropdownMenuItem: ({
    children,
    onClick,
  }: {
    children: any;
    onClick?: () => void;
  }) => (
    <button type="button" onClick={onClick}>
      {children}
    </button>
  ),
}));

import EvidencePage from "./page";

vi.mock('@/lib/pilot-review/use-selective-run', () => ({
  useSelectiveRun: () => ({ selective: false, isLoading: false, byDocument: new Map(), pendingDecisions: null }),
}));
vi.mock('@/lib/pilot-review/use-pilot-findings', () => ({
  usePilotFindings: () => ({
    report: null, isLoading: false, error: null, noAnalysis: true, documents: [], needsDocumentChoice: false, documentUnknown: false,
  }),
}));

describe("EvidencePage highlight mapping", () => {
  beforeEach(() => {
    useDeadlineEvidenceMock.mockReset();
    useDeadlineEvidenceMock.mockReturnValue({ quote: null, unavailable: false });
    useRequestedQuoteMock.mockReset();
    useRequestedQuoteMock.mockReturnValue({ quote: null, unavailable: false });
    useSearchParamsMock.mockReset();
    useProjectDocumentsMock.mockReset();
    useProjectMock.mockReset();
    useDocumentEntitiesMock.mockReset();
    useDocumentAlertsMock.mockReset();
    useDocumentHistoryMock.mockReset();
    useDocumentRelationshipExplanationMock.mockReset();
    useDocumentDetailMock.mockReset();
    reviewApprovalMutateAsyncMock.mockReset();
    reviewAlertMutateAsyncMock.mockReset();
    resolveAlertMutateAsyncMock.mockReset();
    useProjectMock.mockReturnValue({
      data: {
        id: "proj-1",
        name: "Atlas Ridge",
      },
    });

    useSearchParamsMock.mockReturnValue({
      get: vi.fn().mockReturnValue(null),
    });
    useProjectDocumentsMock.mockReturnValue({
      documents: [
        {
          id: "doc-1",
          name: "Contract.pdf",
          type: "contract",
          created_at: "2026-01-20T09:00:00Z",
          updated_at: "2026-01-21T09:00:00Z",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    useDocumentEntitiesMock.mockReturnValue({
      entities: [
        {
          id: "clause-1",
          type: "stakeholder",
          text: "Delay penalty",
          confidence: 92,
          page: 3,
        },
      ],
      highlights: [
        {
          id: "highlight-clause-1",
          entityId: "clause-1",
          page: 3,
          color: "green",
          label: "Delay penalty",
          rects: [],
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    useDocumentAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "alert-1",
          title: "Delay issue",
          description: "Needs review",
          severity: "high",
          status: "open",
          created_at: "2026-01-21T14:23:00Z",
          updated_at: "2026-01-21T16:30:00Z",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    useDocumentHistoryMock.mockReturnValue({
      items: [],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    useDocumentRelationshipExplanationMock.mockReturnValue({
      explanation: null,
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    useDocumentDetailMock.mockReturnValue({
      data: { clauses: [] },
      isLoading: false,
    });
    reviewApprovalMutateAsyncMock.mockResolvedValue({ status: "APPROVED" });
    reviewAlertMutateAsyncMock.mockResolvedValue({
      id: "alert-1",
      title: "Delay issue",
      description: "Needs review",
      severity: "high",
      status: "in_progress",
    });
    resolveAlertMutateAsyncMock.mockResolvedValue({
      id: "alert-1",
      title: "Delay issue",
      description: "Needs review",
      severity: "high",
      status: "resolved",
    });
  });

  it("S4 — a Budget/Schedule reference opens the verified original row with its exact locator and hash", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({
        documentId: "doc-b", revisionId: "rev-b", locator: "Presupuesto!3", expectedHash: "a".repeat(64),
      } as Record<string, string>)[key] ?? null,
    });
    render(<EvidencePage />);
    const panel = screen.getByTestId("structured-source-row-mock");
    expect(panel).toHaveAttribute("data-document", "doc-b");
    expect(panel).toHaveAttribute("data-revision", "rev-b");
    expect(panel).toHaveAttribute("data-locator", "Presupuesto!3");
    expect(panel).toHaveAttribute("data-hash", "a".repeat(64));
  });

  it("S4 — a locator without its revision opens no row (nothing is guessed from a partial reference)", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({ documentId: "doc-b", locator: "Presupuesto!3" } as Record<string, string>)[key] ?? null,
    });
    render(<EvidencePage />);
    expect(screen.queryByTestId("structured-source-row-mock")).not.toBeInTheDocument();
  });

  it("S5 — returns from inspected source evidence to the exact review in the same project", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({
        documentId: "doc-1",
        returnReviewItemId: "review-source-42",
      } as Record<string, string>)[key] ?? null,
    });
    render(<EvidencePage />);
    expect(screen.getByTestId("evidence-return-to-review")).toHaveAttribute(
      "href",
      "/projects/proj-1/review?itemId=review-source-42",
    );
    expect(screen.getByRole("link", { name: /volver a la revisión/i })).toBeInTheDocument();
  });

  it("S5 — never accepts an external URL as a review return destination", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => key === "returnReviewItemId"
        ? "https://outside.invalid/?jump=1"
        : null,
    });
    render(<EvidencePage />);
    const link = screen.getByTestId("evidence-return-to-review");
    expect(link).toHaveAttribute(
      "href",
      "/projects/proj-1/review?itemId=https%3A%2F%2Foutside.invalid%2F%3Fjump%3D1",
    );
    expect(link.getAttribute("href")).not.toMatch(/^https?:/);
  });

  it("blocks a stale A revision and never opens another/current PDF", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({
        documentId: "doc-1", revisionId: "rev-a", highlightId: "clause-52",
      } as Record<string, string>)[key] ?? null,
    });
    useDocumentDetailMock.mockReturnValue({
      data: { id: "doc-1", revision_id: "rev-b", clauses: [
        { id: "clause-52", revision_id: "rev-b", clause_code: "5.2",
          extracted_entities: { evidence_location: { page_number: 3 } } },
      ] }, isLoading: false,
    });
    render(<EvidencePage />);
    expect(screen.getByTestId("evidence-link-revision-unavailable")).toHaveTextContent(
      /versión de la fuente no se puede comprobar/i,
    );
    expect(screen.queryByTestId("viewer-file-url")).not.toBeInTheDocument();
  });

  it("resolves the quote from the finding id in the link, never from text in the URL", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({
        documentId: "doc-1", page: "7", finding: "f-9", q: "1", quote: "TEXTO CONTRACTUAL EN URL",
      } as Record<string, string>)[key] ?? null,
    });
    useDocumentDetailMock.mockReturnValue({
      data: { id: "doc-1", project_id: "proj-1", clauses: [] },
      isLoading: false,
    });

    render(<EvidencePage />);

    expect(useRequestedQuoteMock).toHaveBeenCalledWith("proj-1", {
      page: 7, findingId: "f-9", quoteIndex: 1, revisionId: null, documentId: "doc-1",
    });
  });

  it("opens a deadline quote from the validated project response on the pinned PDF, never from the URL", async () => {
    useSearchParamsMock.mockReturnValue(new URLSearchParams({
      documentId:"doc-1", revisionId:"rev-b", highlightId:"clause-52", deadline:"deadline-1", page:"3", quote:"Texto no autorizado por el servidor",
    }));
    useDocumentDetailMock.mockReturnValue({data:{id:"doc-1",project_id:"proj-1",revision_id:"rev-b",clauses:[]},isLoading:false});
    useDeadlineEvidenceMock.mockReturnValue({quote:{page:8,text:"Delivery is due on December 20."},unavailable:false});
    render(<EvidencePage />);
    expect(await screen.findByRole("status", {name:"Cita mostrada"})).toHaveTextContent("8: Delivery is due on December 20.");
    expect(useDeadlineEvidenceMock).toHaveBeenCalledWith("proj-1", {deadlineId:"deadline-1",documentId:"doc-1",revisionId:"rev-b",clauseId:"clause-52"});
    expect(useRequestedQuoteMock).toHaveBeenCalledWith("proj-1", null);
    expect(screen.getByTestId("viewer-file-url").textContent).toContain("/documents/doc-1/download?revision_id=rev-b");
  });

  it("a finding link loads the PDF of the exact revision the finding was raised on", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({ documentId: "doc-1", page: "7", finding: "f-9", q: "0", findingRevision: "rev-77" } as Record<string, string>)[key] ?? null,
    });
    useDocumentDetailMock.mockReturnValue({ data: { id: "doc-1", project_id: "proj-1", clauses: [] }, isLoading: false });

    render(<EvidencePage />);

    expect(screen.getByTestId("viewer-file-url").textContent).toContain("/documents/doc-1/download?revision_id=rev-77");
  });

  it("says the quote is not available for this document version instead of showing another one", () => {
    useRequestedQuoteMock.mockReturnValue({ quote: null, unavailable: true });
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({ documentId: "doc-1", page: "7", finding: "f-9", q: "9", findingRevision: "r-old" } as Record<string, string>)[key] ?? null,
    });
    useDocumentDetailMock.mockReturnValue({ data: { id: "doc-1", project_id: "proj-1", clauses: [] }, isLoading: false });

    render(<EvidencePage />);

    expect(screen.getByTestId("evidence-quote-unavailable")).toHaveTextContent(
      "Cita no disponible para esta versión del documento",
    );
  });

  it("opens a fresh Report source link without inventing a highlight", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({
        documentId: "doc-1", revisionId: "rev-b",
      } as Record<string, string>)[key] ?? null,
    });
    useDocumentDetailMock.mockReturnValue({
      data: { id: "doc-1", project_id: "proj-1", revision_id: "rev-b", clauses: [] },
      isLoading: false,
    });

    render(<EvidencePage />);

    expect(useDocumentDetailMock).toHaveBeenCalledWith(
      "doc-1", { revision_id: "rev-b" }, expect.objectContaining({
        query: { enabled: true },
      }),
    );
    expect(screen.queryByTestId("evidence-link-revision-unavailable")).not.toBeInTheDocument();
    expect(screen.getByTestId("viewer-file-url")).toHaveTextContent(
      "/documents/doc-1/download?revision_id=rev-b",
    );
    expect(screen.queryByTestId("viewer-active-highlight")).not.toHaveTextContent("source-clause-");
  });

  it("blocks a stale Report source revision without a highlight", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({
        documentId: "doc-1", revisionId: "rev-a",
      } as Record<string, string>)[key] ?? null,
    });
    useDocumentDetailMock.mockReturnValue({
      data: { id: "doc-1", project_id: "proj-1", revision_id: "rev-b", clauses: [] },
      isLoading: false,
    });

    render(<EvidencePage />);

    expect(screen.getByTestId("evidence-link-revision-unavailable")).toBeInTheDocument();
    expect(screen.queryByTestId("viewer-file-url")).not.toBeInTheDocument();
  });

  it("blocks a Report source revision returned by another project", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({
        documentId: "doc-1", revisionId: "rev-b",
      } as Record<string, string>)[key] ?? null,
    });
    useDocumentDetailMock.mockReturnValue({
      data: { id: "doc-1", project_id: "wrong-project", revision_id: "rev-b", clauses: [] },
      isLoading: false,
    });

    render(<EvidencePage />);

    expect(screen.getByTestId("evidence-link-revision-unavailable")).toBeInTheDocument();
    expect(screen.queryByTestId("viewer-file-url")).not.toBeInTheDocument();
  });

  it("uses matching server PDF and clause revision to focus a real source page", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({
        documentId: "doc-1", revisionId: "rev-b", highlightId: "clause-52",
      } as Record<string, string>)[key] ?? null,
    });
    useDocumentDetailMock.mockReturnValue({
      data: { id: "doc-1", project_id: "proj-1", revision_id: "rev-b", clauses: [
        { id: "clause-52", revision_id: "rev-b", clause_code: "5.2",
          title: "Defects", text_start_offset: 10, text_end_offset: 48,
          extracted_entities: { evidence_location: { page_number: 3 } } },
      ] }, isLoading: false,
    });
    render(<EvidencePage />);
    expect(screen.queryByTestId("evidence-link-revision-unavailable")).not.toBeInTheDocument();
    expect(screen.getByTestId("evidence-link-source-clause")).toHaveTextContent("5.2");
    expect(screen.getByTestId("viewer-highlight-ids")).toHaveTextContent("source-clause-clause-52");
    expect(screen.getByTestId("viewer-highlight-ids")).not.toHaveTextContent("highlight-clause-1");
    expect(screen.getByTestId("historical-evidence-read-only")).toHaveTextContent(
      /alertas, los datos extraídos/i,
    );
    expect(screen.queryByRole("button", { name: /approve entity clause-1/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^exportar$/i })).toBeDisabled();
    expect(useDocumentEntitiesMock).toHaveBeenCalledWith(null);
    expect(useDocumentAlertsMock).toHaveBeenCalledWith(null);
    expect(screen.getByTestId("viewer-file-url")).toHaveTextContent(
      "/documents/doc-1/download?revision_id=rev-b",
    );
    expect(useDocumentDetailMock).toHaveBeenCalledWith(
      "doc-1", { revision_id: "rev-b" }, expect.anything(),
    );
  });

  it("does not infer a revision identifier from a legacy document detail", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({
        documentId: "doc-1", revisionId: "rev-a", highlightId: "clause-52",
      } as Record<string, string>)[key] ?? null,
    });
    useDocumentDetailMock.mockReturnValue({
      data: { id: "doc-1", clauses: [
        { id: "clause-52", clause_code: "5.2",
          extracted_entities: { evidence_location: { page_number: 3 } } },
      ] }, isLoading: false,
    });
    render(<EvidencePage />);
    expect(screen.getByTestId("evidence-link-revision-unavailable")).toBeInTheDocument();
    expect(screen.queryByTestId("viewer-file-url")).not.toBeInTheDocument();
  });

  it("blocks PDF access before historical revision metadata has loaded", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({
        documentId: "doc-1", revisionId: "rev-b", highlightId: "clause-52",
      } as Record<string, string>)[key] ?? null,
    });
    useDocumentDetailMock.mockReturnValue({ data: undefined, isLoading: true });
    render(<EvidencePage />);
    expect(screen.getByTestId("evidence-link-revision-unavailable")).toBeInTheDocument();
    expect(screen.queryByTestId("viewer-file-url")).not.toBeInTheDocument();
  });

  it("rejects a matching revision from an unrelated project detail", () => {
    useSearchParamsMock.mockReturnValue({
      get: (key: string) => ({
        documentId: "doc-1", revisionId: "rev-b", highlightId: "clause-52",
      } as Record<string, string>)[key] ?? null,
    });
    useDocumentDetailMock.mockReturnValue({
      data: { id: "doc-1", project_id: "wrong-project", revision_id: "rev-b",
        clauses: [{ id: "clause-52", revision_id: "rev-b" }] },
      isLoading: false,
    });
    render(<EvidencePage />);
    expect(screen.getByTestId("evidence-link-revision-unavailable")).toBeInTheDocument();
    expect(screen.queryByTestId("viewer-file-url")).not.toBeInTheDocument();
  });

  it("maps entity selection to the generated highlight id", () => {
    render(<EvidencePage />);

    fireEvent.click(screen.getByRole("button", { name: /^entity clause-1$/i }));

    expect(screen.getByTestId("viewer-active-highlight")).toHaveTextContent(
      "highlight-clause-1",
    );
  });

  describe("Health → Evidence deep link", () => {
    const documents = [
      { id: "doc-a", name: "Contract A.pdf", type: "contract", created_at: "2026-01-20T09:00:00Z", updated_at: "2026-01-21T09:00:00Z" },
      { id: "doc-b", name: "Contract B.pdf", type: "contract", created_at: "2026-01-22T09:00:00Z", updated_at: "2026-01-23T09:00:00Z" },
    ];

    function linkTo(params: Record<string, string>) {
      useSearchParamsMock.mockReturnValue({ get: (key: string) => params[key] ?? null });
      useProjectDocumentsMock.mockReturnValue({ documents, loading: false, error: null, refetch: vi.fn() });
      // Stable objects per document, like the real hooks: a fresh array on every render would
      // re-trigger the page's derived-state effects without end.
      const perDocument = new Map(
        [null, "doc-a", "doc-b"].map((documentId) => {
          const clause = documentId === "doc-b" ? "clause-b" : documentId === "doc-a" ? "clause-a" : null;
          return [
            documentId,
            {
              entities: clause ? [{ id: clause, type: "stakeholder", text: `Clause of ${documentId}`, confidence: 95, page: 1 }] : [],
              highlights: clause
                ? [{ id: `highlight-${clause}`, entityId: clause, page: 1, color: "green", label: `Clause of ${documentId}`, rects: [] }]
                : [],
              loading: false,
              error: null,
              refetch: vi.fn(),
            },
          ] as const;
        }),
      );
      useDocumentEntitiesMock.mockImplementation((documentId: string | null) => perDocument.get(documentId) ?? perDocument.get(null));
      const noAlerts = { alerts: [], loading: false, error: null, refetch: vi.fn() };
      useDocumentAlertsMock.mockReturnValue(noAlerts);
      useDocumentDetailMock.mockImplementation((documentId: string) => ({
        data: { id: documentId, clauses: [] },
        isLoading: false,
      }));
    }

    it("selects the linked document B and activates its exact clause", () => {
      linkTo({ documentId: "doc-b", highlightId: "clause-b" });

      render(<EvidencePage />);

      const requestedDocuments = useDocumentEntitiesMock.mock.calls.map(([documentId]) => documentId);
      expect(requestedDocuments).toContain("doc-b");
      expect(requestedDocuments).not.toContain("doc-a");
      expect(screen.getByTestId("active-entity-id")).toHaveTextContent("clause-b");
      expect(screen.getByTestId("viewer-active-highlight")).toHaveTextContent("highlight-clause-b");
    });

    it("fails closed when the linked document is not in the project: no other document is opened", () => {
      linkTo({ documentId: "doc-missing", highlightId: "clause-b" });

      render(<EvidencePage />);

      const requestedDocuments = useDocumentEntitiesMock.mock.calls.map(([documentId]) => documentId);
      expect(requestedDocuments).not.toContain("doc-a");
      expect(requestedDocuments).not.toContain("doc-b");
      expect(screen.getByTestId("evidence-link-unavailable")).toHaveTextContent(/documento enlazado no está disponible/i);
      expect(screen.getByTestId("active-entity-id")).toHaveTextContent("none");
    });

    it("states that the linked evidence is missing instead of activating something else", () => {
      linkTo({ documentId: "doc-b", highlightId: "clause-unknown" });

      render(<EvidencePage />);

      expect(screen.getByTestId("evidence-link-unavailable")).toHaveTextContent(/no se encontró la evidencia enlazada en este documento/i);
      expect(screen.getByTestId("active-entity-id")).toHaveTextContent("none");
      expect(useDocumentEntitiesMock.mock.calls.map(([documentId]) => documentId)).not.toContain("doc-a");
    });

    it("activates a source clause from the authoritative document when no semantic sidebar entity represents it", async () => {
      linkTo({ documentId: "doc-b", highlightId: "source-clause-b" });
      const noSemanticEntities = {
        entities: [],
        highlights: [],
        loading: false,
        error: null,
        refetch: vi.fn(),
      };
      const sourceClauseDocument = {
        data: {
          id: "doc-b",
          clauses: [
            {
              id: "source-clause-b",
              clause_code: "7.1",
              title: "Delay penalties",
              full_text: "The contractor shall pay delay penalties.",
              text_start_offset: 120,
              text_end_offset: 164,
              extracted_entities: {
                evidence_location: { page_number: 4 },
              },
            },
          ],
        },
        isLoading: false,
      };
      const noSourceClauseDocument = {
        data: { id: "", clauses: [] },
        isLoading: false,
      };
      useDocumentEntitiesMock.mockReturnValue(noSemanticEntities);
      useDocumentDetailMock.mockImplementation((documentId: string) =>
        documentId === "doc-b" ? sourceClauseDocument : noSourceClauseDocument,
      );

      render(<EvidencePage />);

      await waitFor(() => {
        expect(screen.getByTestId("active-entity-id")).toHaveTextContent(
          "source-clause-b",
        );
      });
      expect(screen.getByTestId("viewer-active-highlight")).toHaveTextContent(
        "source-clause-source-clause-b",
      );
      expect(screen.getByTestId("viewer-highlight-ids")).toHaveTextContent(
        "source-clause-source-clause-b",
      );
      expect(screen.getByTestId("evidence-link-source-clause")).toHaveTextContent(
        /página 4 de la cláusula 7\.1/i,
      );
      expect(screen.getByTestId("evidence-link-source-clause")).toHaveTextContent(
        /la posición exacta no está disponible/i,
      );
      expect(screen.queryByTestId("evidence-link-unavailable")).not.toBeInTheDocument();
    });

    it("S4 — Health opens a DOCX original, shows the exact source quote and never pretends it is a PDF", async () => {
      linkTo({ documentId: "doc-b", highlightId: "clause-b", origin: "health" });
      useProjectDocumentsMock.mockReturnValue({
        documents: documents.map((doc) => ({
          ...doc, name: doc.id === "doc-b" ? "Contract B.docx" : doc.name,
          extension: doc.id === "doc-b" ? "docx" : "pdf",
        })),
        loading: false, error: null, refetch: vi.fn(),
      });
      useDocumentDetailMock.mockImplementation((documentId: string) => ({
        data: documentId === "doc-b" ? {
          id: "doc-b",
          project_id: "proj-1",
          clauses: [{
            id: "clause-b",
            clause_code: "7.1",
            title: "Delay penalties",
            full_text: "The contractor shall pay a delay penalty after seven days.",
            text_start_offset: 12,
            text_end_offset: 77,
            extracted_entities: { evidence_location: { page_number: 4 } },
          }],
        } : { id: documentId, project_id: "proj-1", clauses: [] },
        isLoading: false,
      }));

      render(<EvidencePage />);

      await waitFor(() => {
        expect(screen.getByTestId("evidence-source-excerpt")).toHaveTextContent(
          "The contractor shall pay a delay penalty after seven days.",
        );
      });
      expect(screen.getByTestId("evidence-source-document")).toHaveTextContent("Contract B.docx");
      expect(screen.getByTestId("evidence-native-document")).toHaveTextContent(
        "Documento original DOCX",
      );
      expect(screen.queryByTestId("viewer-file-url")).not.toBeInTheDocument();
      expect(screen.getByTestId("active-entity-id")).toHaveTextContent("clause-b");
      expect(screen.queryByTestId("evidence-link-unavailable")).not.toBeInTheDocument();
    });

    it("S4 — Health source must not resolve to a matching semantic alias without a persisted source clause", async () => {
      linkTo({ documentId: "doc-b", highlightId: "clause-b", origin: "health" });
      // The semantic sidebar contains a matching id, but source clause metadata
      // could not be retrieved from this document. Fail closed.
      render(<EvidencePage />);
      await waitFor(() => {
        expect(screen.getByTestId("evidence-link-unavailable")).toBeInTheDocument();
      });
      expect(screen.queryByTestId("evidence-exact-source")).not.toBeInTheDocument();
      expect(screen.getByTestId("active-entity-id")).toHaveTextContent("none");
    });

    it("S4 — a source clause returned by an unrelated project never becomes Health evidence", async () => {
      linkTo({ documentId: "doc-b", highlightId: "clause-b", origin: "health" });
      useDocumentDetailMock.mockImplementation((documentId: string) => ({
        data: {
          id: documentId,
          project_id: "unrelated-project",
          clauses: [{
            id: "clause-b",
            clause_code: "1.1",
            full_text: "Wrong tenant/project source",
            extracted_entities: { evidence_location: { page_number: 1 } },
          }],
        },
        isLoading: false,
      }));
      render(<EvidencePage />);
      await waitFor(() => {
        expect(screen.getByTestId("evidence-link-unavailable")).toBeInTheDocument();
      });
      expect(screen.queryByTestId("evidence-source-excerpt")).not.toBeInTheDocument();
      expect(screen.queryByText("Wrong tenant/project source")).not.toBeInTheDocument();
    });

    it("keeps the linked document selected with an explanation when a known source clause has no resolvable span", async () => {
      linkTo({ documentId: "doc-b", highlightId: "source-clause-without-page" });
      const noSemanticEntities = {
        entities: [],
        highlights: [],
        loading: false,
        error: null,
        refetch: vi.fn(),
      };
      const sourceOnlyDocument = {
        data: {
          id: "doc-b",
          clauses: [
            {
              id: "source-clause-without-page",
              clause_code: "8.2",
              title: "Source context is available",
              full_text: "The source document contains the referenced obligation.",
              text_start_offset: null,
              text_end_offset: null,
              extracted_entities: {},
            },
          ],
        },
        isLoading: false,
      };
      const noSourceClauseDocument = {
        data: { id: "", clauses: [] },
        isLoading: false,
      };
      useDocumentEntitiesMock.mockReturnValue(noSemanticEntities);
      useDocumentDetailMock.mockImplementation((documentId: string) =>
        documentId === "doc-b" ? sourceOnlyDocument : noSourceClauseDocument,
      );

      render(<EvidencePage />);

      await waitFor(() => {
        expect(screen.getByTestId("evidence-link-document-fallback")).toHaveTextContent(
          /no hay resaltado exacto/i,
        );
      });
      expect(screen.getByTestId("active-entity-id")).toHaveTextContent("none");
      expect(screen.getByTestId("viewer-active-highlight")).toHaveTextContent("none");
      expect(screen.getByTestId("viewer-highlight-ids")).not.toHaveTextContent(
        "source-clause-source-clause-without-page",
      );
      expect(screen.queryByTestId("evidence-link-unavailable")).not.toBeInTheDocument();
    });
  });

  it("maps viewer highlight clicks back to the entity id", () => {
    render(<EvidencePage />);

    fireEvent.click(
      screen.getByRole("button", { name: /trigger viewer highlight/i }),
    );

    expect(screen.getByTestId("active-entity-id")).toHaveTextContent(
      "clause-1",
    );
  });

  it("maps viewer alert highlight clicks back to the alerts panel selection", () => {
    useDocumentAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "alert-1",
          title: "Delay issue",
          description: "Needs review",
          severity: "critical",
          status: "open",
          evidence_json: {
            evidence_location: {
              page_number: 2,
              bbox: [0.1, 0.2, 0.3, 0.4],
              normalized: true,
            },
          },
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<EvidencePage />);

    fireEvent.click(
      screen.getByRole("button", { name: /viewer highlight delay issue/i }),
    );

    expect(screen.getByTestId("viewer-active-highlight")).toHaveTextContent(
      "highlight-alert-1",
    );
    expect(
      screen.getByRole("button", { name: /ir a la alerta delay issue/i }),
    ).toHaveAttribute("aria-pressed", "true");
  });

  it("wires entity approval to the backend approval endpoint with ONE confirmation (the entity's own dialog)", async () => {
    render(<EvidencePage />);

    fireEvent.click(
      screen.getByRole("button", { name: /approve entity clause-1/i }),
    );

    // No second page-level confirmation exists for entities any more.
    expect(screen.queryByText("Confirmar la acción")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(reviewApprovalMutateAsyncMock).toHaveBeenCalledWith({
        resourceType: "stakeholders",
        resourceId: "clause-1",
        data: {
          status: "APPROVED",
          correction_data: undefined,
          feedback_comment: "note",
        },
      });
    });
    expect(screen.getByTestId("mock-decision-failure")).toBeEmptyDOMElement();
  });

  it("shows the fetched project name instead of the raw route id in the evidence subtitle", () => {
    render(<EvidencePage />);

    expect(screen.getByText("Proyecto: Atlas Ridge")).toBeInTheDocument();
    expect(screen.queryByText("Project: proj-1")).not.toBeInTheDocument();
  });

  it("never shows a decision as saved when the server did not persist it", async () => {
    reviewApprovalMutateAsyncMock.mockResolvedValue({ status: "PENDING" });
    render(<EvidencePage />);

    fireEvent.click(screen.getByRole("button", { name: /approve entity clause-1/i }));

    await waitFor(() =>
      expect(screen.getByTestId("mock-decision-failure")).toHaveTextContent(
        /respondió «PENDING» en lugar de «APPROVED»/i,
      ),
    );

    reviewApprovalMutateAsyncMock.mockRejectedValue(new Error("boom"));
    fireEvent.click(screen.getByRole("button", { name: /reject entity clause-1/i }));
    await waitFor(() =>
      expect(screen.getByTestId("mock-decision-failure")).toHaveTextContent(
        /No se pudo guardar la decisión/i,
      ),
    );
  });

  it("requires confirmation before approving or rejecting alerts", async () => {
    render(<EvidencePage />);

    fireEvent.click(screen.getByRole("button", { name: /aprobar alerta/i }));

    expect(screen.getByText("Confirmar la acción")).toBeInTheDocument();
    expect(screen.getByText(/aprobar alert-1/i)).toBeInTheDocument();
    expect(reviewAlertMutateAsyncMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /^confirmar$/i }));

    await waitFor(() => {
      expect(reviewAlertMutateAsyncMock).toHaveBeenCalledWith({
        alertId: "alert-1",
        data: {
          decision: "approve",
          comment: "",
        },
      });
    });

    fireEvent.click(screen.getByRole("button", { name: /rechazar alerta/i }));
    expect(screen.getByText(/rechazar alert-1/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^cancelar$/i }));

    expect(reviewAlertMutateAsyncMock).toHaveBeenCalledTimes(1);
  });

  it("wires alert resolution actions to backend endpoints", async () => {
    render(<EvidencePage />);

    fireEvent.click(screen.getByRole("button", { name: /aprobar alerta/i }));
    fireEvent.click(screen.getByRole("button", { name: /^confirmar$/i }));
    await waitFor(() => {
      expect(
        screen.queryByText("Confirmar la acción"),
      ).not.toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /resolver alerta/i }));

    await waitFor(() => {
      expect(reviewAlertMutateAsyncMock).toHaveBeenCalledWith({
        alertId: "alert-1",
        data: {
          decision: "approve",
          comment: "",
        },
      });
      // Resolver identity is always the authenticated session's user_id
      // (EPIC-OPS-DOCFLOW Stream C); the client must never supply resolved_by.
      expect(resolveAlertMutateAsyncMock).toHaveBeenCalledWith({
        alertId: "alert-1",
        data: {
          resolution: "Resuelta desde el visor de evidencia",
          root_cause: "other",
        },
      });
    });
  });

  it("searches highlights and focuses the selected match", () => {
    useDocumentAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "alert-1",
          title: "Delay issue",
          description: "Needs review",
          severity: "critical",
          status: "open",
          evidence_json: {
            evidence_location: {
              page_number: 2,
              bbox: [0.1, 0.2, 0.3, 0.4],
              normalized: true,
            },
          },
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<EvidencePage />);

    fireEvent.change(
      screen.getByPlaceholderText(/buscar pasajes resaltados en este documento/i),
      {
        target: { value: "delay" },
      },
    );

    expect(screen.getByText(/2 coincidencias/i)).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: /^delay issue pág\. 2$/i }),
    );

    expect(screen.getByTestId("viewer-active-highlight")).toHaveTextContent(
      "highlight-alert-1",
    );
  });

  it("renders an interactive relationship graph and focuses linked evidence from graph nodes", () => {
    useDocumentAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "alert-1",
          title: "Delay issue",
          description: "Needs review",
          severity: "critical",
          status: "open",
          evidence_json: {
            evidence_location: {
              page_number: 2,
              bbox: [0.1, 0.2, 0.3, 0.4],
              normalized: true,
            },
          },
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<EvidencePage />);

    expect(screen.getByText(/mapa de relaciones/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /nodo del grafo clause-1/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /nodo del grafo alert-1/i })).toBeInTheDocument();
    expect(screen.getByText(/1 alerta vinculada/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /nodo del grafo clause-1/i }));

    expect(screen.getByTestId("viewer-active-highlight")).toHaveTextContent(
      "highlight-clause-1",
    );
  });

  it("toggles the relationship section into a 3D viewer mode and keeps graph-node focus wiring", () => {
    useDocumentAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "alert-1",
          title: "Delay issue",
          description: "Needs review",
          severity: "critical",
          status: "open",
          evidence_json: {
            evidence_location: {
              page_number: 2,
              bbox: [0.1, 0.2, 0.3, 0.4],
              normalized: true,
            },
          },
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<EvidencePage />);

    fireEvent.click(screen.getByRole("button", { name: /vista 3d de relaciones/i }));

    expect(screen.getByText(/visor 3d de relaciones/i)).toBeInTheDocument();
    expect(screen.getByText(/capas de profundidad/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /nodo del grafo clause-1/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /nodo del grafo clause-1/i }));

    expect(screen.getByTestId("viewer-active-highlight")).toHaveTextContent(
      "highlight-clause-1",
    );

    fireEvent.click(screen.getByRole("button", { name: /vista de mapa/i }));

    expect(screen.getByText(/mapa de relaciones/i)).toBeInTheDocument();
  });

  it("renders an evidence evolution timeline from persisted evidence history events", () => {
    useDocumentAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "alert-1",
          title: "Delay issue",
          description: "Needs review",
          severity: "critical",
          status: "open",
          created_at: "2026-01-21T14:23:00Z",
          updated_at: "2026-01-21T16:30:00Z",
          evidence_json: {
            evidence_location: {
              page_number: 2,
              bbox: [0.1, 0.2, 0.3, 0.4],
              normalized: true,
            },
          },
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
    useDocumentHistoryMock.mockReturnValue({
      items: [
        {
          id: "document-uploaded-doc-1",
          title: "Document uploaded",
          detail: "Contract.pdf",
          occurredAt: "2026-01-20T09:00:00Z",
        },
        {
          id: "document-parsed-doc-1",
          title: "Document parsed",
          detail: "12 clauses extracted",
          occurredAt: "2026-01-21T09:15:00Z",
        },
        {
          id: "alert-history-alert-1-reviewed",
          title: "Alert reviewed",
          detail: "Delay issue",
          occurredAt: "2026-01-21T15:00:00Z",
        },
      ],
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<EvidencePage />);

    const timelineHeading = screen.getByText(/cronología de la evidencia/i);
    expect(timelineHeading).toBeInTheDocument();
    expect(screen.getByText(/document uploaded/i)).toBeInTheDocument();
    expect(screen.getByText(/document parsed/i)).toBeInTheDocument();
    expect(screen.getByText(/alert reviewed/i)).toBeInTheDocument();
    expect(screen.getAllByText(/2026-01-21/i).length).toBeGreaterThan(0);
    expect(
      screen.queryByText(/current snapshot derived from document and alert timestamps/i),
    ).not.toBeInTheDocument();
  });

  it("renders an AI explanation of the current evidence relationships from the live graph data", () => {
    useDocumentRelationshipExplanationMock.mockReturnValue({
      explanation: {
        summary: "This document connects 2 extracted clauses to 2 active alerts.",
        strongestCluster:
          "The strongest relationship cluster centers on delay penalty.",
        reviewPriority:
          "Review priority is elevated because 1 alert is critical.",
        latestSignal: "Most recent signal: notice gap.",
        citations: [
          {
            clauseId: "clause-1",
            clauseCode: "CL-001",
            label: "Delay penalty",
            page: 3,
            reason: "Linked to active alert",
          },
          {
            clauseId: "clause-2",
            clauseCode: "CL-002",
            label: "Notice requirements",
            page: 5,
            reason: "Linked to active alert",
          },
        ],
      },
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    render(<EvidencePage />);

    expect(screen.getByText(/explicación de relaciones/i)).toBeInTheDocument();
    expect(
      screen.getByText(/this document connects 2 extracted clauses to 2 active alerts/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/the strongest relationship cluster centers on delay penalty/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/review priority is elevated because 1 alert is critical/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/most recent signal: notice gap/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/resumen basado en reglas de los vínculos de evidencia visibles actualmente/i)).toBeInTheDocument();
    expect(screen.getByText(/cl-001 · delay penalty/i)).toBeInTheDocument();
    expect(screen.getByText(/pág\. 3 · linked to active alert/i)).toBeInTheDocument();
  });

  it("opens evidence templates and previews the selected review template", () => {
    render(<EvidencePage />);

    fireEvent.click(screen.getByRole("button", { name: /plantillas de revisión/i }));

    expect(screen.getByText(/empezar desde una plantilla de revisión/i)).toBeInTheDocument();
    expect(
      screen.getByText(/empezar desde una plantilla de revisión/i).closest("[role='dialog']"),
    ).toHaveClass("bg-background/95", "shadow-2xl");
    expect(screen.getByRole("button", { name: /claims review/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /technical audit/i }));

    expect(screen.getByText(/technical audit focus/i)).toBeInTheDocument();
    expect(screen.getByText(/specification compliance/i)).toBeInTheDocument();
    expect(screen.getByText(/design-change evidence/i)).toBeInTheDocument();
  });

  it("uses surfaced toolbar controls and confirmation dialogs", () => {
    render(<EvidencePage />);

    expect(screen.getByRole("button", { name: /actualizar/i })).toHaveClass(
      "bg-background/95",
      "shadow-sm",
    );
    expect(screen.getByRole("button", { name: /plantillas de revisión/i })).toHaveClass(
      "bg-background/95",
      "shadow-sm",
    );

    fireEvent.click(screen.getByRole("button", { name: /aprobar alerta/i }));

    expect(
      screen.getByText("Confirmar la acción").closest("[role='dialog']"),
    ).toHaveClass("bg-background/95", "shadow-2xl");
  });

  it("exports the active evidence view to JSON, CSV, and PDF", async () => {
    const popupDocument = {
      write: vi.fn(),
      close: vi.fn(),
    };
    const popupWindow = {
      document: popupDocument,
      focus: vi.fn(),
      print: vi.fn(),
    };
    const openSpy = vi
      .spyOn(window, "open")
      .mockReturnValue(popupWindow as unknown as Window);
    const createObjectUrlSpy = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:evidence-export");
    const revokeObjectUrlSpy = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => undefined);
    const appendSpy = vi.spyOn(document.body, "appendChild");
    const removeSpy = vi.spyOn(document.body, "removeChild");
    const anchorClickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);

    render(<EvidencePage />);

    fireEvent.click(screen.getByRole("button", { name: /exportar json/i }));
    fireEvent.click(screen.getByRole("button", { name: /exportar csv/i }));
    fireEvent.click(screen.getByRole("button", { name: /exportar pdf/i }));

    expect(createObjectUrlSpy).toHaveBeenCalledTimes(2);
    expect(anchorClickSpy).toHaveBeenCalledTimes(2);
    expect(appendSpy).toHaveBeenCalled();
    expect(removeSpy).toHaveBeenCalled();
    expect(revokeObjectUrlSpy).toHaveBeenCalledWith("blob:evidence-export");
    expect(openSpy).toHaveBeenCalled();
    expect(popupDocument.write).toHaveBeenCalledWith(
      expect.stringContaining("Contract.pdf"),
    );
    expect(popupWindow.print).toHaveBeenCalled();
  });
});
