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
      coverage_status: "LEGACY",
    });
    const ok = (data: unknown) => ({ data, isLoading: false, isSuccess: true, isError: false, error: null });

    it.each([
      { label: "discontinuous", status: "COMPLETE_WITH_GAPS", pages: [
        { page_start: 1, page_end: 39, status: "EXAMINED" },
        { page_start: 41, page_end: 74, status: "NOT_EXAMINED" },
      ], controls: undefined, expected: "COMPLETE_WITH_GAPS", valid: false },
      { label: "missing with invalid controls", status: "COMPLETE_WITH_GAPS", pages: undefined,
        controls: ["INVALID"], expected: "COMPLETE_WITH_GAPS", valid: false },
      { label: "truncated", status: "COMPLETE", pages: [
        { page_start: 1, page_end: 39, status: "EXAMINED" },
      ], controls: undefined, expected: "UNKNOWN", valid: false },
      { label: "complete", status: "COMPLETE", pages: [
        { page_start: 1, page_end: 74, status: "EXAMINED" },
      ], controls: undefined, expected: "COMPLETE", valid: true },
      { label: "valid partial", status: "COMPLETE_WITH_GAPS", pages: [
        { page_start: 1, page_end: 39, status: "EXAMINED" },
        { page_start: 40, page_end: 74, status: "NOT_EXAMINED" },
      ], controls: ["EPC-02"], expected: "COMPLETE_WITH_GAPS", valid: true },
      { label: "missing status", status: undefined, pages: undefined,
        controls: ["INVALID"], expected: "UNKNOWN", valid: false },
    ])("keeps global coverage honest for $label with zero findings", async ({ status, pages, controls, expected, valid }) => {
      const usePilotFindings = await loadHook();
      alertsMock.mockReturnValue(ok({ items: [], total: 0, selective_reviews: [{
        ...review("r1", 0), coverage_status: status, page_count: 74,
        section_coverage: pages, unexamined_controls: controls,
      }] }));
      const { result } = renderHook(() => usePilotFindings("p1"));
      expect(result.current.report?.coverageStatus).toBe(expected);
      expect(Boolean(result.current.report?.sectionCoverage)).toBe(valid);
      expect(result.current.report?.findings).toHaveLength(0);
    });

    it("0 alerts with a completed analysis: a report with the 20 controls, never the HITL queue", async () => {
      const usePilotFindings = await loadHook();
      alertsMock.mockReturnValue(ok({ items: [], total: 0, selective_reviews: [review("r1", 0, coverage({ "EPC-02": "AUSENTE" }))] }));
      const { result } = renderHook(() => usePilotFindings("p1"));
      expect(result.current.report?.findings).toHaveLength(0);
      expect(result.current.report?.selective).toBe(true);
      expect(result.current.report?.integrity).toBe("ok");
      expect(result.current.report?.coverage).toHaveLength(20);
      expect(result.current.report?.coverageStatus).toBe("LEGACY");
      expect(result.current.noAnalysis).toBe(false);
      expect(queueMock.mock.calls[0][1].query.enabled).toBe(false);
    });

    it.each([
      ["missing", { epc_control_id: "EPC-01" }],
      ["null", { epc_control_id: "EPC-01", status: null }],
      ["blank", { epc_control_id: "EPC-01", status: " " }],
      ["non-string", { epc_control_id: "EPC-01", status: 1 }],
      ["unknown", { epc_control_id: "EPC-01", status: "UNKNOWN" }],
    ])("preserves a duplicate control with %s status through the report to fail closed", async (_label, duplicate) => {
      const usePilotFindings = await loadHook();
      const { controlStatusTable } = await import("./findings");
      alertsMock.mockReturnValue(ok({
        items: [],
        total: 0,
        selective_reviews: [{
          ...review("r1", 0),
          control_coverage: [
            ...coverage({ "EPC-01": "CUBIERTO", "EPC-02": "CUBIERTO", "EPC-03": "AUSENTE" }),
            duplicate,
          ],
        }],
      }));
      const { result } = renderHook(() => usePilotFindings("p1"));
      const report = result.current.report;
      expect(report?.selective).toBe(true);
      const rows = controlStatusTable(report?.findings ?? [], report?.coverage);
      expect(rows.find((r) => r.controlId === "EPC-01")?.status).toBe("NO_EVALUADO");
      expect(rows.find((r) => r.controlId === "EPC-02")?.status).toBe("CUBIERTO");
      expect(rows.find((r) => r.controlId === "EPC-03")?.status).toBe("AUSENTE");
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

    it("several documents: the latest selective run is shown until another document is requested", async () => {
      const usePilotFindings = await loadHook();
      const data = {
        items: [alertIn("a-old", "r1", "EPC-01", "2026-12-01T10:00:00Z"), alertIn("b-new", "r2", "EPC-02", "2026-12-08T10:00:00Z")],
        total: 2,
        selective_reviews: [review("r1", 1, coverage({ "EPC-01": "CUBIERTO" })), review("r2", 1, coverage({ "EPC-02": "CON_RIESGO" }), "d2")],
      };
      alertsMock.mockReturnValue(ok(data));
      const latest = renderHook(() => usePilotFindings("p1")).result.current;
      expect(latest.needsDocumentChoice).toBe(false);
      expect(latest.report?.revisionId).toBe("r2");
      expect(latest.selectedDocumentId).toBe("d2");
      expect(latest.report?.findings.map((f) => f.id)).toEqual(["b-new"]);
      expect(latest.documents.map((d) => d.documentId)).toEqual(["d1", "d2"]);
      // The latest run is the one whose alerts were created last, not the last entry of the list.
      alertsMock.mockReturnValue(ok({ ...data, selective_reviews: [...data.selective_reviews].reverse() }));
      expect(renderHook(() => usePilotFindings("p1")).result.current.report?.revisionId).toBe("r2");
      alertsMock.mockReturnValue(ok({
        ...data,
        items: [alertIn("a-new", "r1", "EPC-01", "2026-12-12T10:00:00Z"), alertIn("b-old", "r2", "EPC-02", "2026-12-08T10:00:00Z")],
      }));
      expect(renderHook(() => usePilotFindings("p1")).result.current.report?.revisionId).toBe("r1");
      alertsMock.mockReturnValue(ok(data));
      const first = renderHook(() => usePilotFindings("p1", { documentId: "d1" })).result.current;
      expect(first.report?.revisionId).toBe("r1");
      expect(first.report?.findings.map((f) => f.id)).toEqual(["a-old"]);
      expect(first.report?.coverage?.find((c) => c.controlId === "EPC-02")?.status).toBe("NO_EVALUADO");
      const second = renderHook(() => usePilotFindings("p1", { documentId: "d2" })).result.current;
      expect(second.report?.findings.map((f) => f.id)).toEqual(["b-new"]);
    });

    it("B1 alerts without a matching selective_reviews entry are an unaccredited read, never a legacy result", async () => {
      const usePilotFindings = await loadHook();
      alertsMock.mockReturnValue(ok({ items: [alertIn("a1", "r1")], total: 1 }));
      const { result } = renderHook(() => usePilotFindings("p1"));
      expect(result.current.report?.source).toBe("alerts");
      expect(result.current.report?.selective).toBe(false);
      expect(result.current.report?.coverageStatus).toBe("UNKNOWN");
    });

    it("a document the list does not know shows nothing (stale link) instead of another document", async () => {
      const usePilotFindings = await loadHook();
      alertsMock.mockReturnValue(ok({ items: [alertIn("a1", "r1")], total: 1, selective_reviews: [review("r1", 1)] }));
      const { result } = renderHook(() => usePilotFindings("p1", { documentId: "zzz" }));
      expect(result.current.documentUnknown).toBe(true);
      expect(result.current.report).toBeNull();
    });

    it("the same document listed twice is flagged instead of merged", async () => {
      const usePilotFindings = await loadHook();
      alertsMock.mockReturnValue(ok({ items: [], total: 0, selective_reviews: [review("r1", 0), review("r2", 0)] }));
      const { result } = renderHook(() => usePilotFindings("p1", { documentId: "d1" }));
      expect(result.current.report?.integrity).toBe("mismatch");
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

  it("publishes the server decision counts of the selected analysis (Enmienda 1) and ignores malformed ones", async () => {
    const usePilotFindings = await loadHook();
    const review = (counts: unknown) => ({
      document_id: "d1", document_revision_id: "r1", finding_count: 1, control_coverage: [], counts,
    });
    const item = { ...b1Alert, alert_metadata: { ...b1Alert.alert_metadata, document_revision_id: "r1" } };
    alertsMock.mockReturnValue({
      data: {
        items: [item], total: 1,
        selective_reviews: [review({ confirmed_human: 1, accepted_auto: 30, dismissed: 2, pending_decision: 4 })],
      },
      isLoading: false, isSuccess: true, isError: false, error: null,
    });
    const { result } = renderHook(() => usePilotFindings("p1"));
    expect(result.current.report?.decisionCounts).toEqual(
      { confirmedHuman: 1, acceptedAuto: 30, dismissed: 2, pendingDecision: 4 });
    alertsMock.mockReturnValue({
      data: { items: [item], total: 1, selective_reviews: [review({ confirmed_human: 1, accepted_auto: -2 })] },
      isLoading: false, isSuccess: true, isError: false, error: null,
    });
    const again = renderHook(() => usePilotFindings("p1"));
    expect(again.result.current.report?.decisionCounts).toBeNull();
  });
});
