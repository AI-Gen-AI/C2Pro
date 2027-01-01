/**
 * Test Suite ID: TASK-1347
 * Route Coverage: Project alerts page uses generated backend alerts client
 */
import { renderWithProviders, screen, waitFor } from "@/src/tests/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AlertsPage from "./page";

vi.mock('@/lib/pilot-review/use-selective-run', () => ({
  useSelectiveRun: () => ({ selective: false, isLoading: false, byDocument: new Map(), pendingDecisions: null }),
}));
vi.mock('@/lib/pilot-review/use-pilot-findings', () => ({
  usePilotFindings: () => ({
    report: null, isLoading: false, error: null, noAnalysis: true, documents: [], needsDocumentChoice: false, documentUnknown: false,
  }),
}));

const useProjectAlertsQueryMock = vi.fn();
const alertReviewCenterMock = vi.fn();
const reviewAlertMock = vi.fn();
const resolveAlertMock = vi.fn();
const invalidateQueriesMock = vi.fn();
const getProjectDeadlinesMock = vi.fn();

vi.mock("@/lib/alerts/deadlines-api", async (original) => ({
  ...(await original<typeof import("@/lib/alerts/deadlines-api")>()),
  getProjectDeadlines: (...args: unknown[]) => getProjectDeadlinesMock(...args),
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "proj-real-42" }),
}));

vi.mock("@/lib/api/generated/alerts/alerts", () => ({
  useListProjectAlertsApiV1AlertsProjectsProjectIdGet: (...args: unknown[]) =>
    useProjectAlertsQueryMock(...args),
  reviewAlertApiV1AlertsAlertIdReviewPost: (...args: unknown[]) =>
    reviewAlertMock(...args),
  resolveAlertApiV1AlertsAlertIdResolvePost: (...args: unknown[]) =>
    resolveAlertMock(...args),
  getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey: (id: string) => [
    "/api/v1/alerts/projects/" + id,
  ],
}));

vi.mock("@/lib/api/generated/coherence-dashboard/coherence-dashboard", () => ({
  getGetCoherenceDashboardApiCoherenceDashboardProjectIdGetQueryKey: (id: string) => [
    "/api/coherence/dashboard/" + id,
  ],
}));

vi.mock("@tanstack/react-query", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@tanstack/react-query")>();
  return {
    ...actual,
    useQueryClient: () => ({ invalidateQueries: invalidateQueriesMock }),
  };
});

vi.mock("@/hooks/useProjectAlerts", () => ({
  useProjectAlerts: () => ({
    alerts: [],
    loading: false,
    error: null,
  }),
}));

vi.mock("@/components/features/alerts/AlertReviewCenter", () => ({
  AlertReviewCenter: (props: {
    projectId: string;
    alerts: Array<{
      title: string;
      assignee?: string;
      clauseId?: string;
      addressableClauseId?: string;
      sourceDocumentId?: string;
      evidenceClaim?: string;
      evidenceQuote?: string;
      status?: string;
    }>;
    onApprove?: (alertId: string) => Promise<void>;
    onReject?: (alertId: string, reason: string) => Promise<void>;
    onResolve?: (alertId: string, resolution: string, rootCause?: string) => Promise<void>;
  }) => {
    alertReviewCenterMock(props);
    return (
      <div>
        <div>Alert review for {props.projectId}</div>
        {props.alerts.map((alert) => (
          <div key={alert.title}>
            <span>{alert.title}</span>
            <span>{alert.assignee ?? "—"}</span>
            <span>{alert.clauseId ?? "—"}</span>
          </div>
        ))}
      </div>
    );
  },
}));

describe("Project alerts route", () => {
  beforeEach(() => {
    useProjectAlertsQueryMock.mockReset();
    alertReviewCenterMock.mockReset();
    reviewAlertMock.mockReset();
    resolveAlertMock.mockReset();
    invalidateQueriesMock.mockReset();
    getProjectDeadlinesMock.mockReset();
    getProjectDeadlinesMock.mockResolvedValue({ items: [] });
    reviewAlertMock.mockResolvedValue({});
    resolveAlertMock.mockResolvedValue({});
    invalidateQueriesMock.mockResolvedValue(undefined);
  });

  afterEach(() => vi.unstubAllEnvs());

  it.each([
    ["development", "1", true],
    ["development", "0", false],
    ["production", "1", false],
  ] as const)("only shows the mock in opted-in development (%s, flag %s)", async (nodeEnv, flag, visible) => {
    vi.stubEnv("NODE_ENV", nodeEnv);
    vi.stubEnv("NEXT_PUBLIC_PREVIEW_DEADLINE_ALERTS", flag);
    useProjectAlertsQueryMock.mockReturnValue({ data: { items: [] }, isLoading: false, error: null });
    renderWithProviders(<AlertsPage />);
    expect(screen.getByText("Alert review for proj-real-42")).toBeVisible();
    if (visible) {
      expect(screen.getByRole("region", { name: "Alertas de plazo" })).toBeVisible();
      expect(screen.getByText(/Los cambios son simulados y no se guardan/)).toBeVisible();
      expect(getProjectDeadlinesMock).not.toHaveBeenCalled();
    } else {
      expect(await screen.findByText(/No hay plazos contractuales/)).toBeVisible();
      expect(getProjectDeadlinesMock).toHaveBeenCalledWith("proj-real-42", expect.any(AbortSignal));
      expect(screen.queryByText(/Datos de ejemplo/)).not.toBeInTheDocument();
    }
    expect(reviewAlertMock).not.toHaveBeenCalled();
    expect(resolveAlertMock).not.toHaveBeenCalled();
  });

  it("does not offer generic approve or resolve actions for canonical deadline records", async () => {
    useProjectAlertsQueryMock.mockReturnValue({data:{items:[
      {id:"canonical-1",rule_code:"contract_deadline",category:"schedule",severity:"low",status:"open",message:"Una alerta ya mostrada en plazos"},
      {id:"general-1",rule_code:"TIME-1",category:"schedule",severity:"low",status:"open",message:"Otra alerta"},
    ]},isLoading:false,error:null});
    renderWithProviders(<AlertsPage />);
    expect(screen.getByText("Otra alerta")).toBeVisible();
    expect(screen.queryByText("Una alerta ya mostrada en plazos")).not.toBeInTheDocument();
    expect(await screen.findByText(/No hay plazos contractuales/)).toBeVisible();
  });

  it("loads project alerts through the generated backend query", async () => {
    useProjectAlertsQueryMock.mockReturnValue({
      data: {
        items: [
          {
            id: "alert-1",
            project_id: "proj-real-42",
            tenant_id: "tenant-1",
            rule_code: "TIME-001",
            category: "TIME",
            severity: "critical",
            message: "Schedule drift",
            status: "open",
            source_clause_id: "11111111-1111-4111-8111-111111111111",
            detection_evidence: {
              source_clause_id: "11111111-1111-4111-8111-111111111111",
              source_document_id: "22222222-2222-4222-8222-222222222222",
              claim: "Milestone gap detected",
              quote: "Milestone B starts thirty days later",
            },
            created_at: "2026-03-29T00:00:00Z",
          },
        ],
      },
      isLoading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);

    await waitFor(() =>
      expect(useProjectAlertsQueryMock).toHaveBeenCalledWith("proj-real-42", undefined),
    );
    const reviewProps = alertReviewCenterMock.mock.calls[0][0];
    expect(reviewProps).toEqual(
      expect.objectContaining({
        projectId: "proj-real-42",
        alerts: [
          expect.objectContaining({
            title: "Schedule drift",
            severity: "critical",
            status: "pending",
          }),
        ],
      }),
    );
    expect(reviewProps.alerts[0]).not.toHaveProperty("assignee");
    expect(reviewProps.alerts[0]).toEqual(
      expect.objectContaining({
        clauseId: "11111111-1111-4111-8111-111111111111",
        addressableClauseId: "11111111-1111-4111-8111-111111111111",
        sourceDocumentId: "22222222-2222-4222-8222-222222222222",
        evidenceClaim: "Milestone gap detected",
        evidenceQuote: "Milestone B starts thirty days later",
      }),
    );
    expect(screen.getByText(/alert review for proj-real-42/i)).toBeInTheDocument();
    expect(screen.queryByText(/legal\.reviewer|finance\.analyst|project\.manager/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/clause-alert-1/i)).not.toBeInTheDocument();
  });

  it("S4: carries only well-formed Budget/Schedule source pointers from the persisted detection evidence", async () => {
    useProjectAlertsQueryMock.mockReturnValue({
      data: {
        items: [
          {
            id: "alert-s4",
            project_id: "proj-real-42",
            tenant_id: "tenant-1",
            rule_code: "DET-CRS-CONBUD",
            category: "BUDGET",
            severity: "high",
            message: "Budget exceeds contract",
            status: "open",
            detection_evidence: {
              claim: "budget_total exceeds contract_total",
              structured_sources: [
                { family: "budget", document_id: "d-1", revision_id: "r-1", source_locator: "Presupuesto!3", blob_sha256: "a".repeat(64) },
                { family: "contract", document_id: "d-2", revision_id: "r-2", source_locator: "x" },
                { family: "budget", document_id: "d-1", revision_id: "r-1", source_locator: "" },
              ],
            },
            created_at: "2026-11-01T00:00:00Z",
          },
        ],
      },
      isLoading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);

    await waitFor(() => expect(alertReviewCenterMock).toHaveBeenCalled());
    const [mapped] = alertReviewCenterMock.mock.calls[0][0].alerts;
    expect(mapped.structuredSources).toEqual([
      { family: "budget", documentId: "d-1", revisionId: "r-1", sourceLocator: "Presupuesto!3", blobSha256: "a".repeat(64) },
    ]);
  });

  it("maps canonical persisted alert states after reload", () => {
    useProjectAlertsQueryMock.mockReturnValue({
      data: {
        items: [
          { id: "a1", category: "TIME", severity: "high", message: "A", status: "acknowledged" },
          { id: "a2", category: "LEGAL", severity: "medium", message: "B", status: "dismissed" },
          { id: "a3", category: "SCOPE", severity: "low", message: "C", status: "resolved" },
        ],
      },
      isLoading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);
    const reviewProps = alertReviewCenterMock.mock.calls[0][0];
    expect(reviewProps.alerts.map((alert: { status: string }) => alert.status)).toEqual([
      "approved",
      "rejected",
      "approved",
    ]);
  });

  it("persists review and resolution actions then refreshes alerts and coherence", async () => {
    useProjectAlertsQueryMock.mockReturnValue({
      data: {
        items: [
          { id: "a1", category: "TIME", severity: "high", message: "A", status: "open" },
        ],
      },
      isLoading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);
    const reviewProps = alertReviewCenterMock.mock.calls[0][0];

    await reviewProps.onApprove("a1");
    expect(reviewAlertMock).toHaveBeenCalledWith("a1", {
      decision: "approve",
      comment: "",
    });

    await reviewProps.onReject("a1", "False positive");
    expect(reviewAlertMock).toHaveBeenCalledWith("a1", {
      decision: "reject",
      comment: "False positive",
    });

    await reviewProps.onResolve("a1", "Underlying issue fixed", "schedule_delay");
    expect(resolveAlertMock).toHaveBeenCalledWith("a1", {
      resolution: "Underlying issue fixed",
      root_cause: "schedule_delay",
    });

    expect(invalidateQueriesMock).toHaveBeenCalledWith({
      queryKey: ["/api/v1/alerts/projects/proj-real-42"],
    });
    expect(invalidateQueriesMock).toHaveBeenCalledWith({
      queryKey: ["/api/coherence/dashboard/proj-real-42"],
    });
  });



  it("JV1-A30d: carries the Review severity source, readable status and finding review evidence", () => {
    useProjectAlertsQueryMock.mockReturnValue({
      data: {
        items: [
          {
            id: "a-finding",
            category: "LEGAL",
            rule_code: "AI_EXTRACTED",
            severity: "low",
            severity_status: "UNASSESSED",
            severity_proposed: null,
            message: "Penalty without cap",
            status: "open",
            finding_source: {
              review_document_id: "44444444-4444-4444-8444-444444444444",
              clause_ref: "12.3",
              quote: "The Contractor shall pay 0.5% per day",
              page_number: 7,
            },
          },
          {
            id: "a-proposed",
            category: "LEGAL",
            severity: "low",
            severity_status: "PROPOSED_UNVALIDATED",
            severity_proposed: "high",
            message: "Proposed",
            status: "investigating",
          },
          {
            id: "a-rule",
            category: "SCOPE",
            rule_code: "AUDIT_INCOMPLETE",
            severity: "ultra-critical",
            message: "Coherence Score withheld",
            status: "open",
            detection_evidence: { source_clause_id: "__AUDIT_INCOMPLETE__", source_locator: "__AUDIT_INCOMPLETE__" },
          },
        ],
      },
      isLoading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);
    const [finding, proposed, ...rest] = alertReviewCenterMock.mock.calls[0][0].alerts;

    expect(finding).toEqual(
      expect.objectContaining({
        severityStatus: "UNASSESSED",
        backendStatus: "open",
        ruleCode: "AI_EXTRACTED",
        clauseLabel: "12.3",
        findingReview: {
          documentId: "44444444-4444-4444-8444-444444444444",
          quote: "The Contractor shall pay 0.5% per day",
          pageNumber: 7,
        },
      }),
    );
    expect(finding).not.toHaveProperty("severityProposed");
    expect(proposed).toEqual(
      expect.objectContaining({
        severityStatus: "PROPOSED_UNVALIDATED",
        severityProposed: "high",
        backendStatus: "investigating",
      }),
    );
    expect(proposed).not.toHaveProperty("findingReview");
    // F5: the coherence-gating system alert (rule_code AUDIT_INCOMPLETE) is not a contract finding: it is
    // dropped from the list and replaced by a Spanish note.
    expect(rest).toHaveLength(0);
    expect(screen.getByTestId("coherence-unavailable-note")).toHaveTextContent(
      "Índice de coherencia no disponible: faltan presupuesto y cronograma",
    );
  });
});
