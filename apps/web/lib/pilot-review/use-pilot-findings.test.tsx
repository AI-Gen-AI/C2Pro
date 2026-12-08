import { renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const alertsMock = vi.hoisted(() => vi.fn());
const queueMock = vi.hoisted(() => vi.fn());
const findingsFn = vi.hoisted(() => vi.fn());
const useQueryMock = vi.hoisted(() => vi.fn());

async function loadHook() {
  vi.resetModules();
  vi.doMock("@clerk/nextjs", () => ({ useAuth: () => ({ orgId: "o", userId: "u" }) }));
  vi.doMock("@/lib/api/generated/alerts/alerts", () => ({
    useListProjectAlertsApiV1AlertsProjectsProjectIdGet: alertsMock,
  }));
  vi.doMock("@/lib/api/generated/hitl/hitl", () => ({ useListReviewQueueApiV1HitlQueueGet: queueMock }));
  vi.doMock("@/lib/api/generated/hitl-findings/hitl-findings", () => ({
    listReviewFindingsApiV1HitlReviewsReviewRowIdFindingsGet: findingsFn,
  }));
  vi.doMock("@tanstack/react-query", () => ({ useQuery: useQueryMock }));
  vi.doMock("@/components/features/review/useReviewCapabilities", () => ({ reviewFindingsKey: () => ["k"] }));
  return (await import("./use-pilot-findings")).usePilotFindings;
}

const b1Alert = {
  id: "a1", message: "Riesgo", created_at: "2026-12-08T10:00:00Z", approval_status: "PENDING",
  severity_status: "PROPOSED_UNVALIDATED",
  alert_metadata: { epc_control_id: "EPC-01", finding_type: "RIESGO", document_id: "d1", severity_proposed: "high" },
};

beforeEach(() => {
  vi.clearAllMocks();
  useQueryMock.mockReturnValue({ data: undefined, isLoading: false, error: null });
  queueMock.mockReturnValue({ data: undefined, isLoading: false, isSuccess: false, error: null });
});

describe("usePilotFindings", () => {
  it("builds the report from B1 alerts without the HITL queue", async () => {
    const usePilotFindings = await loadHook();
    alertsMock.mockReturnValue({ data: { items: [b1Alert] }, isLoading: false, isSuccess: true, isError: false, error: null });
    const { result } = renderHook(() => usePilotFindings("p1"));
    expect(result.current.report?.source).toBe("alerts");
    expect(result.current.report?.documentId).toBe("d1");
    expect(result.current.noAnalysis).toBe(false);
    expect(queueMock.mock.calls[0][1].query.enabled).toBe(false);
  });

  it("falls back to the legacy queue only when there are no B1 alerts", async () => {
    const usePilotFindings = await loadHook();
    alertsMock.mockReturnValue({ data: { items: [] }, isLoading: false, isSuccess: true, isError: false, error: null });
    renderHook(() => usePilotFindings("p1"));
    expect(queueMock.mock.calls[0][1].query.enabled).toBe(true);
  });

  it("with neither source it reports an explicit empty state, not a blank page", async () => {
    const usePilotFindings = await loadHook();
    alertsMock.mockReturnValue({ data: { items: [] }, isLoading: false, isSuccess: true, isError: false, error: null });
    queueMock.mockReturnValue({ data: { items: [] }, isLoading: false, isSuccess: true, error: null });
    const { result } = renderHook(() => usePilotFindings("p1"));
    expect(result.current.report).toBeNull();
    expect(result.current.noAnalysis).toBe(true);
    expect(result.current.error).toBeNull();
  });
});
