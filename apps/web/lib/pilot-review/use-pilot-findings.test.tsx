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

  describe("B1 selective_reviews", () => {
    const ids = Array.from({ length: 20 }, (_, i) => `EPC-${String(i + 1).padStart(2, "0")}`);
    const coverage = (overrides: Record<string, string> = {}) =>
      ids.map((id) => ({ epc_control_id: id, status: overrides[id] ?? "NO_EVALUADO" }));
    const alertIn = (id: string, revision: string, control = "EPC-01", created = "2026-12-08T10:00:00Z") => ({
      ...b1Alert, id, created_at: created,
      alert_metadata: { ...b1Alert.alert_metadata, epc_control_id: control, document_revision_id: revision },
    });
    const review = (revision: string, count: number, cov = coverage(), document = "d1") => ({
      document_id: document, document_revision_id: revision, finding_count: count, control_coverage: cov,
    });
    const ok = (data: unknown) => ({ data, isLoading: false, isSuccess: true, isError: false, error: null });

    it("0 alerts with a completed analysis: a report with the 20 controls, never the HITL queue", async () => {
      const usePilotFindings = await loadHook();
      alertsMock.mockReturnValue(ok({ items: [], total: 0, selective_reviews: [review("r1", 0, coverage({ "EPC-02": "AUSENTE" }))] }));
      const { result } = renderHook(() => usePilotFindings("p1"));
      expect(result.current.report?.findings).toHaveLength(0);
      expect(result.current.report?.selective).toBe(true);
      expect(result.current.report?.integrity).toBe("ok");
      expect(result.current.report?.coverage).toHaveLength(20);
      expect(result.current.noAnalysis).toBe(false);
      expect(queueMock.mock.calls[0][1].query.enabled).toBe(false);
    });

    it("38 findings, 6 gated: coverage comes from the published rows and counts reconcile", async () => {
      const usePilotFindings = await loadHook();
      const items = Array.from({ length: 38 }, (_, i) => alertIn(`a${i}`, "r1"));
      alertsMock.mockReturnValue(ok({ items, total: 38, selective_reviews: [review("r1", 38, coverage({ "EPC-01": "CON_RIESGO" }))] }));
      const { result } = renderHook(() => usePilotFindings("p1"));
      expect(result.current.report?.findings).toHaveLength(38);
      expect(result.current.report?.findingCount).toBe(38);
      expect(result.current.report?.integrity).toBe("ok");
    });

    it("finding_count that does not match the revision's alerts, or a truncated page, is flagged", async () => {
      const usePilotFindings = await loadHook();
      alertsMock.mockReturnValue(ok({ items: [alertIn("a1", "r1")], total: 1, selective_reviews: [review("r1", 3)] }));
      expect(renderHook(() => usePilotFindings("p1")).result.current.report?.integrity).toBe("mismatch");
      alertsMock.mockReturnValue(ok({ items: [alertIn("a1", "r1")], total: 5, selective_reviews: [review("r1", 1)] }));
      expect(renderHook(() => usePilotFindings("p1")).result.current.report?.integrity).toBe("mismatch");
    });

    it("isolates by document revision: another revision's alerts and coverage never leak in", async () => {
      const usePilotFindings = await loadHook();
      alertsMock.mockReturnValue(ok({
        items: [alertIn("old", "r1", "EPC-01", "2026-12-01T10:00:00Z"), alertIn("new", "r2", "EPC-02", "2026-12-08T10:00:00Z")],
        total: 2,
        selective_reviews: [review("r1", 1, coverage({ "EPC-01": "CUBIERTO" })), review("r2", 1, coverage({ "EPC-02": "CON_RIESGO" }), "d2")],
      }));
      const { result } = renderHook(() => usePilotFindings("p1"));
      expect(result.current.report?.revisionId).toBe("r2");
      expect(result.current.report?.documentId).toBe("d2");
      expect(result.current.report?.findings.map((f) => f.id)).toEqual(["new"]);
      expect(result.current.report?.coverage?.find((c) => c.controlId === "EPC-01")?.status).toBe("NO_EVALUADO");
    });

    it("duplicated revision entries are flagged instead of merged", async () => {
      const usePilotFindings = await loadHook();
      alertsMock.mockReturnValue(ok({ items: [], total: 0, selective_reviews: [review("r1", 0), review("r1", 0)] }));
      expect(renderHook(() => usePilotFindings("p1")).result.current.report?.integrity).toBe("mismatch");
    });

    it("a read error is an error and never falls back to the HITL queue", async () => {
      const usePilotFindings = await loadHook();
      alertsMock.mockReturnValue({ data: undefined, isLoading: false, isSuccess: false, isError: true, error: new Error("x") });
      const { result } = renderHook(() => usePilotFindings("p1"));
      expect(result.current.error).toBeTruthy();
      expect(result.current.report).toBeNull();
      expect(queueMock.mock.calls[0][1].query.enabled).toBe(false);
    });
  });
});
