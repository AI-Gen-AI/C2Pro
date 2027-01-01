/**
 * Test Suite ID: TS-UD-COH-V1-09
 * Coverage: Coherence v1 score-version UX and audit-incomplete banner
 */
import { render, screen } from "@/src/tests/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";

import { CoherenceClient } from "./CoherenceClient";
import type { DashboardSummary } from "@/lib/api/contracts";

const listProjectAlertsMock = vi.fn();

vi.mock("@/components/coherence/CoherenceGauge", () => ({
  CoherenceGauge: ({ score, partial }: { score: number; partial?: { covered: number; total: number } }) => (
    <div>
      <span>Gauge {score}</span>
      {partial ? <span>{`Índice parcial · calculado con ${partial.covered} de ${partial.total} áreas`}</span> : null}
    </div>
  ),
}));

vi.mock("@/components/coherence/BreakdownChart", () => ({
  BreakdownChart: () => <div>Breakdown chart</div>,
}));

vi.mock("@/components/coherence/RadarView", () => ({
  RadarView: () => <div>Radar chart</div>,
}));

vi.mock("@/components/coherence/AlertsDistribution", () => ({
  AlertsDistribution: ({
    critical,
    high,
    medium,
    low,
  }: {
    critical: number;
    high: number;
    medium: number;
    low: number;
  }) => (
    <div>
      Alerts chart critical:{critical} high:{high} medium:{medium} low:{low}
    </div>
  ),
}));

vi.mock("@/components/coherence/CategoryDetail", () => ({
  CategoryDetail: () => <div>Category detail</div>,
}));

vi.mock("@/components/coherence/ScoreCard", () => ({
  ScoreCard: ({
    category,
    score,
    alertCount,
    onClick,
  }: {
    category: string;
    score: number;
    alertCount: number;
    onClick?: () => void;
  }) => (
    <button type="button" onClick={onClick}>
      {category} {score} alerts:{alertCount}
    </button>
  ),
}));

// The card's content (documents, B1 wording, next step) is covered in CoherenceNotReadyCard.test.tsx.
vi.mock("@/components/coherence/CoherenceNotReadyCard", () => ({
  CoherenceNotReadyCard: ({ projectId }: { projectId: string }) => (
    <div data-testid="coherence-not-ready">card for {projectId}</div>
  ),
}));

vi.mock("@/lib/api/generated/alerts/alerts", () => ({
  useListProjectAlertsApiV1AlertsProjectsProjectIdGet: (...args: unknown[]) =>
    listProjectAlertsMock(...args),
}));

describe("CoherenceClient v1 UX", () => {
  beforeEach(() => {
    listProjectAlertsMock.mockReset();
    listProjectAlertsMock.mockReturnValue({
      data: { items: [] },
      isLoading: false,
      error: null,
    });
  });

  it("renders no internal v1 announcement banner for scored audits", () => {
    render(
      <CoherenceClient
        summary={{
          project_id: "proj-1",
          tenant_id: "tenant-1",
          coherence_score: 82,
          global_score: 82,
          sub_scores: { BUDGET: 80 },
          weights_used: { BUDGET: 1 },
          alert_count: 2,
          document_count: 3,
          methodology_version: "v1",
          score_version: "coherence-v1",
          score_reason: null,
          score_missing_dimensions: [],
          last_updated: "2026-05-01T00:00:00Z",
        }}
      />,
    );

    expect(screen.queryByText(/coherence score v1 is active/i)).not.toBeInTheDocument();
    expect(screen.getByText("(v1)")).toBeInTheDocument();
    expect(screen.getByText(/gauge 82/i)).toBeInTheDocument();
  });

  it("labels the result «incluye hallazgos aceptados por C2Pro» only when the summary says so", () => {
    const summary = {
      project_id: "proj-1",
      tenant_id: "tenant-1",
      coherence_score: 82,
      global_score: 82,
      sub_scores: { BUDGET: 80 },
      weights_used: { BUDGET: 1 },
      alert_count: 2,
      document_count: 3,
      methodology_version: "v1",
      score_version: "coherence-v1",
      score_reason: null,
      score_missing_dimensions: [],
      last_updated: "2026-05-01T00:00:00Z",
    } as DashboardSummary;
    const { rerender } = render(<CoherenceClient summary={summary} />);
    expect(screen.queryByTestId("coherence-auto-accepted-label")).not.toBeInTheDocument();
    rerender(
      <CoherenceClient
        summary={{
          ...summary,
          includes_auto_accepted: true,
          includes_auto_accepted_label: "incluye hallazgos aceptados por C2Pro",
        }}
      />,
    );
    expect(screen.getByTestId("coherence-auto-accepted-label")).toHaveTextContent(
      "Resultado: incluye hallazgos aceptados por C2Pro.",
    );
  });

  it("uses real alert severities and categories for distribution and category counts", async () => {
    const user = userEvent.setup();
    listProjectAlertsMock.mockReturnValue({
      data: {
        items: [
          { id: "a1", rule_code: "DET-CRS-CONBUD", severity: "critical", category: "BUDGET", status: "open", message: "Budget risk" },
          { id: "a2", rule_code: "DET-CRS-NEGMARGIN", severity: "high", category: "BUDGET", status: "open", message: "Budget drift" },
          { id: "a3", rule_code: "ADV-SCHDEAD-PROVISIONAL", severity: "medium", category: "TIME", status: "open", message: "Schedule drift" },
          { id: "a4", rule_code: "R-RESPONSIBILITY-01", severity: "low", category: "LEGAL", status: "open", message: "Legal wording" },
          // A contract-review finding is not a coherence alert: it must not inflate the distribution.
          { id: "a5", rule_code: "AI_EXTRACTED", severity: "high", category: "LEGAL", status: "open", message: "Review finding", finding_source: { review_document_id: "d1" } },
        ],
      },
      isLoading: false,
      error: null,
    });

    render(
      <CoherenceClient
        summary={{
          project_id: "proj-1",
          tenant_id: "tenant-1",
          coherence_score: 82,
          global_score: 82,
          sub_scores: { BUDGET: 80, TIME: 70 },
          weights_used: { BUDGET: 0.5, TIME: 0.5 },
          alert_count: 4,
          document_count: 3,
          methodology_version: "v1",
          score_version: "coherence-v1",
          score_reason: null,
          score_missing_dimensions: [],
          last_updated: "2026-05-01T00:00:00Z",
        }}
      />,
    );

    expect(listProjectAlertsMock).toHaveBeenCalledWith("proj-1", undefined);
    await user.click(screen.getAllByRole("button", { name: /^alertas$/i })[0]);

    expect(screen.getByText(/alerts chart critical:1 high:1 medium:1 low:1/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /budget 80 alerts:2/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /time 70 alerts:1/i })).toBeInTheDocument();
  });

  it("renders an honest alert-data placeholder when alerts are unavailable", async () => {
    const user = userEvent.setup();
    listProjectAlertsMock.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error("alerts unavailable"),
    });

    render(
      <CoherenceClient
        summary={{
          project_id: "proj-1",
          tenant_id: "tenant-1",
          coherence_score: 82,
          global_score: 82,
          sub_scores: { BUDGET: 80 },
          weights_used: { BUDGET: 1 },
          alert_count: 4,
          document_count: 3,
          methodology_version: "v1",
          score_version: "coherence-v1",
          score_reason: null,
          score_missing_dimensions: [],
          last_updated: "2026-05-01T00:00:00Z",
        }}
      />,
    );

    await user.click(screen.getAllByRole("button", { name: /^alertas$/i })[0]);

    expect(screen.getByText(/sin datos de alertas/i)).toBeInTheDocument();
    expect(screen.queryByText(/alerts chart/i)).not.toBeInTheDocument();
  });

  it("renders categories_v2 instead of the v1 sub-category grid when the v2 payload is present", () => {
    render(
      <CoherenceClient
        summary={{
          project_id: "proj-1",
          tenant_id: "tenant-1",
          coherence_score: 82,
          global_score: 82,
          sub_scores: { BUDGET: 80 },
          weights_used: { BUDGET: 1 },
          alert_count: 2,
          document_count: 3,
          methodology_version: "v2",
          score_version: "coherence-v2",
          score_reason: null,
          score_missing_dimensions: [],
          last_updated: "2026-05-01T00:00:00Z",
          categories_v2: {
            project_id: "proj-1",
            version: "coherence-v2",
            generated_at: "2026-07-11T00:00:00Z",
            global: {
              coherence_score: 82,
              completeness_score: 90,
              technical_reliability_index: 95,
              status: "scored",
              score_reason: null,
              active_weight: 1,
            },
            categories: [
              {
                category: "BUDGET",
                status: "scored",
                coherence_score: 80,
                evidence_coverage: 0.8,
                technical_reliability: 0.9,
                evidence_freshness: 0.75,
                applicability_reason: null,
                score_explanation: null,
                missing_evidence: [],
                detected_conflicts: [],
                recommendation: "Review budget deltas.",
              },
            ],
          },
        }}
      />,
    );

    expect(screen.getByText("Categorías basadas en evidencia")).toBeInTheDocument();
    expect(screen.getByText("Review budget deltas.")).toBeInTheDocument();
    expect(screen.queryByText("Sub-Category Breakdown")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /budget 80 alerts/i })).not.toBeInTheDocument();
  });
});

describe("CoherenceClient demo view: discrepancies first, orientative index below", () => {
  const base = {
    project_id: "proj-1",
    tenant_id: "tenant-1",
    coherence_score: 75,
    global_score: 75,
    weights_used: { SCOPE: 0.2, BUDGET: 0.2, QUALITY: 0.1, TECHNICAL: 0.2, LEGAL: 0.15, TIME: 0.15 },
    alert_count: 3,
    document_count: 3,
    methodology_version: "v1",
    score_version: "coherence-v1" as const,
    score_reason: null,
    score_missing_dimensions: [],
    last_updated: "2026-05-01T00:00:00Z",
    exposure: { validated: 49, projected: 68, pending_reason: null, sub_scores: [] },
  };

  beforeEach(() => {
    listProjectAlertsMock.mockReset();
    listProjectAlertsMock.mockReturnValue({
      data: {
        items: [
          {
            id: "t1",
            rule_code: "DET-CRS-NEGMARGIN",
            severity: "high",
            category: "BUDGET",
            status: "open",
            message: "budget_total (15,350,000) exceeds contract_total (14,800,000) by 3.7%",
            coherence_facts: { kind: "AMOUNT", contract_total: 14800000, budget_total: 15350000, currency: "EUR" },
          },
        ],
      },
      isLoading: false,
      error: null,
    });
  });

  it("puts «Discrepancias entre documentos» before «Índice de coherencia (orientativo)»", () => {
    render(<CoherenceClient summary={{ ...base, sub_scores: { TECHNICAL: 82, LEGAL: 82, TIME: 82, SCOPE: 0, BUDGET: 0, QUALITY: 0 } }} />);
    const discrepancies = screen.getByRole("heading", { name: "Discrepancias entre documentos" });
    const index = screen.getByRole("heading", { name: "Índice de coherencia (orientativo)" });
    expect(discrepancies.compareDocumentPosition(index) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getAllByTestId("triad-discrepancy-row")).toHaveLength(1);
  });

  it("does not render the exposure panel on the Coherencia tab", () => {
    render(<CoherenceClient summary={{ ...base, sub_scores: { TECHNICAL: 82 } }} />);
    expect(screen.queryByText(/Exposición del proyecto/i)).not.toBeInTheDocument();
  });

  it("labels the index as partial when any of the six areas lacks evidence", () => {
    render(<CoherenceClient summary={{ ...base, sub_scores: { TECHNICAL: 82, LEGAL: 82, TIME: 82, SCOPE: 0, BUDGET: 0, QUALITY: null } }} />);
    expect(screen.getByText(/Índice parcial · calculado con 3 de 6 áreas/)).toBeInTheDocument();
  });

  it("does not call the index partial when all six areas have evidence", () => {
    render(
      <CoherenceClient
        summary={{ ...base, sub_scores: { TECHNICAL: 82, LEGAL: 82, TIME: 82, SCOPE: 70, BUDGET: 60, QUALITY: 75 } }}
      />,
    );
    expect(screen.queryByText(/Índice parcial/)).not.toBeInTheDocument();
  });
});

describe("CoherenceClient v1 incomplete score UX", () => {
  beforeEach(() => {
    listProjectAlertsMock.mockReset();
    listProjectAlertsMock.mockReturnValue({
      data: { items: [] },
      isLoading: false,
      error: null,
    });
  });
  it("with no computable index shows ONE card instead of the empty index and the unknown matrix", () => {
    render(
      <CoherenceClient
        summary={{
          project_id: "proj-1",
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
          exposure: {
            validated: null,
            projected: null,
            pending_reason: "INSUFFICIENT_EVIDENCE",
            sub_scores: ["SCOPE", "BUDGET", "TIME", "TECHNICAL", "LEGAL", "QUALITY"].map((dimension) => ({
              dimension, validated: null, projected: null, pending_reason: "INSUFFICIENT_EVIDENCE",
            })),
          },
        } as never}
      />,
    );

    expect(screen.getByTestId("coherence-not-ready")).toBeInTheDocument();
    expect(screen.getByTestId("coherence-not-ready")).toHaveTextContent("card for proj-1");
    // Nothing of the empty index: no exposure tables, no DESCONOCIDO matrix, no view buttons, no gauge.
    expect(screen.queryByTestId("exposure-panel")).not.toBeInTheDocument();
    expect(screen.queryByText(/DESCONOCID/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Evidencia insuficiente/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /desglose|radar|alertas/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/gauge/i)).not.toBeInTheDocument();
  });

  it("never shows the exposure index without a score: only the not-ready card", () => {
    render(
      <CoherenceClient
        summary={{
          project_id: "proj-1",
          tenant_id: "tenant-1",
          coherence_score: null,
          global_score: null,
          sub_scores: {},
          weights_used: {},
          alert_count: 0,
          document_count: 3,
          methodology_version: "v1",
          score_version: "coherence-v1",
          score_reason: null,
          score_missing_dimensions: [],
          last_updated: "2026-05-01T00:00:00Z",
          evaluation_is_stale: false,
          exposure: {
            validated: 60,
            projected: 70,
            pending_reason: null,
            sub_scores: ["SCOPE", "BUDGET", "TIME", "TECHNICAL", "LEGAL", "QUALITY"].map((dimension) => ({
              dimension, validated: 60, projected: 70, pending_reason: null,
            })),
          },
        } as never}
      />,
    );
    expect(screen.getByTestId("coherence-not-ready")).toBeInTheDocument();
    expect(screen.queryByTestId("exposure-panel")).not.toBeInTheDocument();
  });

  it("with an incomplete triad shows no score tiles, radar or 0/100 even if the backend sent zeros", () => {
    listProjectAlertsMock.mockReturnValue({
      data: { items: [{ id: "w1", rule_code: "AUDIT_INCOMPLETE", severity: "medium", category: "SCOPE", status: "open", message: "x" }] },
      isLoading: false, error: null,
    });
    const { container } = render(
      <CoherenceClient
        summary={{
          project_id: "proj-1", tenant_id: "t", coherence_score: 0, global_score: 0,
          sub_scores: { SCOPE: 0, BUDGET: 0, QUALITY: 0, TECHNICAL: 0, LEGAL: 0, TIME: 0 },
          weights_used: { SCOPE: 0.2, BUDGET: 0.2 }, alert_count: 6, document_count: 1,
          methodology_version: "v1", score_version: "coherence-v1", score_reason: "insufficient_evidence",
          score_missing_dimensions: ["BUDGET", "TIME"], last_updated: null, evaluation_is_stale: false,
        } as never}
      />,
    );
    expect(screen.getByTestId("coherence-not-ready")).toBeInTheDocument();
    expect(screen.queryByText("Desglose por categorías")).toBeNull();
    expect(container.textContent).not.toMatch(/0\/100|Critical|Crítico/);
    expect(screen.queryByRole("button", { name: "Radar" })).toBeNull();
  });

  it("view buttons and tooltip are in Spanish", async () => {
    render(
      <CoherenceClient
        summary={{
          project_id: "proj-1", tenant_id: "t", coherence_score: 80, global_score: 80,
          sub_scores: { SCOPE: 80 }, weights_used: { SCOPE: 1 }, alert_count: 0, document_count: 3,
          methodology_version: "v1", score_version: "coherence-v1", last_updated: null, evaluation_is_stale: false,
        } as never}
      />,
    );
    for (const name of ["Desglose", "Radar", "Alertas"]) {
      expect(screen.getByRole("button", { name })).toBeInTheDocument();
    }
    expect(screen.queryByRole("button", { name: /^(breakdown|alerts)$/i })).not.toBeInTheDocument();
  });

  it("withholds a stale backend score instead of presenting it as current", () => {
    render(
      <CoherenceClient
        summary={{
          project_id: "proj-1",
          tenant_id: "tenant-1",
          coherence_score: 82,
          global_score: 82,
          sub_scores: { BUDGET: 80 },
          weights_used: { BUDGET: 1 },
          alert_count: 1,
          document_count: 1,
          methodology_version: "v1",
          score_version: "coherence-v1",
          score_reason: "not_evaluated",
          score_missing_dimensions: [],
          evaluation_is_stale: true,
          last_updated: "2026-05-01T00:00:00Z",
        }}
      />,
    );

    expect(
      screen.getByText(/aporta las dimensiones que faltan para obtener el índice de coherencia completo/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/gauge 82/i)).not.toBeInTheDocument();
  });
});

describe("JV1-A30d score withheld by an active alert", () => {
  const scored: DashboardSummary = {
    project_id: "proj-1",
    tenant_id: "tenant-1",
    coherence_score: 90,
    global_score: 90,
    sub_scores: {},
    weights_used: {},
    alert_count: 1,
    document_count: 3,
    methodology_version: "v1",
    score_version: "coherence-v1",
    score_reason: null,
    score_missing_dimensions: [],
    last_updated: "2026-05-01T00:00:00Z",
  };

  beforeEach(() => {
    listProjectAlertsMock.mockReset();
  });

  it("shows 'No disponible' instead of the dashboard number while the alert is active", () => {
    listProjectAlertsMock.mockReturnValue({
      data: {
        items: [
          {
            id: "a1",
            rule_code: "AUDIT_INCOMPLETE",
            severity: "medium",
            category: "SCOPE",
            status: "acknowledged",
            message: "Coherence Score withheld",
          },
        ],
      },
      isLoading: false,
      error: null,
    });

    render(<CoherenceClient summary={scored} />);

    // A withheld index is the not-ready card, never the gauge or tiles.
    expect(screen.getByTestId("coherence-not-ready")).toBeInTheDocument();
    expect(screen.queryByText(/gauge/i)).not.toBeInTheDocument();
    expect(screen.queryByText("90")).not.toBeInTheDocument();
  });

  it("keeps the score when the withheld alert was dismissed", () => {
    listProjectAlertsMock.mockReturnValue({
      data: {
        items: [
          {
            id: "a1",
            rule_code: "AUDIT_INCOMPLETE",
            severity: "medium",
            category: "SCOPE",
            status: "dismissed",
            message: "Coherence Score withheld",
          },
        ],
      },
      isLoading: false,
      error: null,
    });

    render(<CoherenceClient summary={scored} />);

    expect(screen.getByText("Gauge 90")).toBeInTheDocument();
    expect(screen.queryByTestId("coherence-score-unavailable")).not.toBeInTheDocument();
  });

  it("does not count an unassessed finding's placeholder as a low-severity alert", async () => {
    listProjectAlertsMock.mockReturnValue({
      data: {
        items: [
          { id: "a1", rule_code: "R-RESPONSIBILITY-01", severity: "high", category: "LEGAL", status: "open", message: "Assessed" },
          {
            id: "a2",
            rule_code: "R-RESPONSIBILITY-01",
            severity: "low",
            severity_status: "UNASSESSED",
            category: "LEGAL",
            status: "open",
            message: "Unassessed finding",
          },
        ],
      },
      isLoading: false,
      error: null,
    });

    render(<CoherenceClient summary={scored} />);
    await userEvent.click(screen.getByRole("button", { name: "Alertas" }));

    expect(screen.getByText(/alerts chart critical:0 high:1 medium:0 low:0/i)).toBeInTheDocument();
  });
});
