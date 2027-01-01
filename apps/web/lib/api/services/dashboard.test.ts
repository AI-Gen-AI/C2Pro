/**
 * Test Suite ID: TASK-021
 * Service Coverage: dashboard data loaders use fetch-safe API contracts.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  getDashboardSummary,
  getProjectQuickViewSummary,
  listProjects,
} from "@/lib/api/services/dashboard";

describe("dashboard service contract alignment", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  it("loads project list items from the frontend proxy and falls back to an empty list", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          items: [
            { id: "proj-1", name: "Project One" },
            { id: "proj-2", name: "Project Two" },
          ],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(listProjects()).resolves.toEqual([
      expect.objectContaining({ id: "proj-1", name: "Project One" }),
      expect.objectContaining({ id: "proj-2", name: "Project Two" }),
    ]);
    expect(fetchMock).toHaveBeenCalledWith("/api/v1/projects", {signal: expect.any(AbortSignal)});

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({}), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    await expect(listProjects()).resolves.toEqual([]);
  });

  it("normalizes dashboard summary fallbacks and numeric maps", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          global_score: "92",
          sub_scores: { scope: "88", legal: 94 },
          weights_used: null,
          alert_count: undefined,
          document_count: "3",
          methodology_version: undefined,
          last_updated: "2026-03-29T00:00:00.000Z",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(getDashboardSummary("proj-1")).resolves.toEqual({
      project_id: "proj-1",
      tenant_id: "",
      coherence_score: 92,
      global_score: 92,
      sub_scores: { scope: 88, legal: 94 },
      weights_used: {},
      alert_count: 0,
      document_count: 3,
      methodology_version: "unknown",
      score_version: null,
      score_reason: null,
      score_missing_dimensions: [],
      last_updated: "2026-03-29T00:00:00.000Z",
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/coherence/dashboard/proj-1",
      { signal: expect.any(AbortSignal) },
    );
  });

  it("preserves nullable v1 score metadata for insufficient-evidence audits", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          project_id: "proj-null",
          tenant_id: "tenant-1",
          coherence_score: null,
          global_score: null,
          sub_scores: null,
          weights_used: null,
          alert_count: 1,
          document_count: 1,
          methodology_version: "v1",
          score_version: "coherence-v1",
          score_reason: "insufficient_evidence",
          score_missing_dimensions: ["schedule", "budget"],
          last_updated: "2026-05-01T00:00:00Z",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(getDashboardSummary("proj-null")).resolves.toEqual({
      project_id: "proj-null",
      tenant_id: "tenant-1",
      coherence_score: null,
      global_score: null,
      sub_scores: {},
      weights_used: {},
      alert_count: 1,
      document_count: 1,
      methodology_version: "v1",
      score_version: "coherence-v1",
      score_reason: "insufficient_evidence",
      score_missing_dimensions: ["schedule", "budget"],
      last_updated: "2026-05-01T00:00:00Z",
    });
  });

  it("preserves unknown and accredited zero scores from the quick-view contract", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ project_id: "proj-null", coherence_score: null }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    await expect(getProjectQuickViewSummary("proj-null")).resolves.toMatchObject({
      coherence_score: null,
    });

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ project_id: "proj-zero", coherence_score: 0 }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    await expect(getProjectQuickViewSummary("proj-zero")).resolves.toMatchObject({
      coherence_score: 0,
    });
  });

  it("preserves optional exposure and explicit freshness without converting nulls or zero", async () => {
    const exposure = {
      validated: null, projected: 0, pending_reason: "COVERAGE_GAPS",
      sub_scores: ["SCOPE", "BUDGET", "TIME", "TECHNICAL", "LEGAL", "QUALITY"].map(dimension => ({
        dimension, validated: null, projected: null, pending_reason: "INSUFFICIENT_EVIDENCE",
      })),
    };
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({
      project_id: "synthetic-project", coherence_score: 97, exposure, evaluation_is_stale: false,
    })));
    const summary = await getDashboardSummary("synthetic-project");
    expect(summary.exposure).toEqual(exposure);
    expect(summary.evaluation_is_stale).toBe(false);
    expect(summary.coherence_score).toBe(97);
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ project_id: "synthetic-project" })));
    const older = await getDashboardSummary("synthetic-project");
    expect(older).not.toHaveProperty("exposure");
    expect(older).not.toHaveProperty("evaluation_is_stale");
  });

  it("maps the nullable categories_v2 payload through the dashboard summary", async () => {
    const categoriesV2 = {
      project_id: "proj-v2",
      version: "coherence-v2",
      generated_at: "2026-07-11T00:00:00Z",
      global: {
        coherence_score: null,
        completeness_score: 45,
        technical_reliability_index: 92,
        status: "partial",
        score_reason: "missing active evidence",
        active_weight: 0.4,
      },
      categories: [
        {
          category: "BUDGET",
          status: "scored",
          coherence_score: 82,
          evidence_coverage: 0.75,
          technical_reliability: 0.9,
          evidence_freshness: 0.8,
          applicability_reason: "Budget evidence found",
          score_explanation: null,
          missing_evidence: [],
          detected_conflicts: [{ title: "Budget total mismatch" }],
          recommendation: "Review contract and budget totals.",
        },
      ],
    };

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          project_id: "proj-v2",
          tenant_id: "tenant-1",
          coherence_score: null,
          global_score: null,
          sub_scores: null,
          weights_used: null,
          alert_count: 1,
          document_count: 3,
          methodology_version: "v2",
          score_version: "coherence-v2",
          categories_v2: categoriesV2,
          last_updated: "2026-07-11T00:00:00Z",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(getDashboardSummary("proj-v2")).resolves.toEqual(
      expect.objectContaining({
        project_id: "proj-v2",
        categories_v2: categoriesV2,
      }),
    );
  });

  it("uses backend URLs when server-side loading is requested", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ items: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    await listProjects({ server: true });

    expect(fetchMock).toHaveBeenCalledWith(
      "http://localhost:8000/api/v1/projects",
      { signal: expect.any(AbortSignal) },
    );
  });

  it("passes server authorization headers through to coherence dashboard requests", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          project_id: "proj-auth",
          tenant_id: "tenant-1",
          coherence_score: 77,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    await getDashboardSummary("proj-auth", {
      server: true,
      headers: { Authorization: "Bearer clerk-server-token" },
    });

    expect(fetchMock).toHaveBeenCalledWith(
      "http://localhost:8000/api/v1/coherence/dashboard/proj-auth",
      {
        headers: { Authorization: "Bearer clerk-server-token" },
        signal: expect.any(AbortSignal),
      },
    );
  });
});
