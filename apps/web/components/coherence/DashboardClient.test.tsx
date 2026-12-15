/**
 * Test Suite ID: TASK-014
 * Dashboard UI interaction coverage
 */
import type { ReactNode } from "react";
import { fireEvent, render, screen } from "@/src/tests/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DashboardClient } from "./DashboardClient";

vi.mock("@/components/coherence/CoherenceGauge", () => ({
  CoherenceGauge: ({
    score,
    documentsAnalyzed,
  }: {
    score: number;
    documentsAnalyzed: number;
  }) => (
    <div>
      Gauge {score} / {documentsAnalyzed}
    </div>
  ),
}));

vi.mock("@/components/coherence/BreakdownChart", () => ({
  BreakdownChart: ({ data }: { data: Array<{ name: string; score: number }> }) => (
    <div>Breakdown {data.map((entry) => `${entry.name}:${entry.score}`).join(",")}</div>
  ),
}));

vi.mock("@/components/coherence/RadarView", () => ({
  RadarView: ({
    data,
  }: {
    data: Array<{ category: string; score: number; target: number }>;
  }) => <div>Radar {data.map((entry) => `${entry.category}:${entry.score}`).join(",")}</div>,
}));

vi.mock("@/components/coherence/AlertsDistribution", () => ({
  AlertsDistribution: ({ medium }: { medium: number }) => <div>Alerts {medium}</div>,
}));

vi.mock("@/components/coherence/CategoryDetail", () => ({
  CategoryDetail: ({
    category,
    onClose,
  }: {
    category: string;
    onClose: () => void;
  }) => (
    <div>
      <div>Detail {category}</div>
      <button type="button" onClick={onClose}>
        Close Detail
      </button>
    </div>
  ),
}));

vi.mock("@/components/coherence/ScoreCard", () => ({
  ScoreCard: ({
    category,
    score,
    selected,
    onClick,
  }: {
    category: string;
    score: number;
    selected?: boolean;
    onClick?: () => void;
  }) => (
    <button type="button" onClick={onClick}>
      {selected ? "Selected" : "Card"} {category} {score}
    </button>
  ),
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    href,
    ...rest
  }: {
    children: ReactNode;
    href: string;
    [key: string]: unknown;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const dashboardData = {
  project_id: "proj-1",
  tenant_id: "tenant-1",
  coherence_score: 86,
  global_score: 86,
  sub_scores: {
    BUDGET: 72,
    LEGAL: 91,
    SCOPE: 64,
  },
  weights_used: {
    BUDGET: 0.3,
    LEGAL: 0.4,
    SCOPE: 0.3,
  },
  alert_count: 5,
  document_count: 8,
  methodology_version: "v1",
  last_updated: "2026-03-29T00:00:00Z",
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("DashboardClient", () => {
  it("renders the breakdown view by default with project context", () => {
    render(<DashboardClient data={dashboardData} projectName="Alpha Project" />);

    expect(screen.getByText(/proyecto \/ alpha project/i)).toBeInTheDocument();
    expect(screen.getByText(/panel de coherencia/i)).toBeInTheDocument();
    expect(screen.getByText(/gauge 86 \/ 8/i)).toBeInTheDocument();
    expect(screen.getByText(/breakdown presupuesto:72,legal:91,alcance:64/i)).toBeInTheDocument();
  });

  it("switches to the radar view when selected", () => {
    render(<DashboardClient data={dashboardData} projectName="Alpha Project" />);

    fireEvent.click(screen.getByRole("button", { name: /^radar$/i }));

    expect(screen.getByText(/radar presupuesto:72,legal:91,alcance:64/i)).toBeInTheDocument();
  });

  it("switches to the alerts view and passes the alert count", () => {
    render(<DashboardClient data={dashboardData} projectName="Alpha Project" />);

    fireEvent.click(screen.getByRole("button", { name: /^alertas$/i }));

    expect(screen.getByText("Alerts 5")).toBeInTheDocument();
  });

  it("supports switching between dashboard layout presets", () => {
    const { container } = render(
      <DashboardClient data={dashboardData} projectName="Alpha Project" />,
    );

    expect(container.querySelector("[data-layout='overview']")).toBeInTheDocument();
    expect(
      screen.getByText(
        "La plantilla ejecutiva mantiene la vista general con una distribución equilibrada de puntuaciones.",
      ),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /vista enfocada/i }));

    expect(container.querySelector("[data-layout='focus']")).toBeInTheDocument();
    expect(screen.getByText("La vista enfocada destaca el análisis de coherencia seleccionado.")).toBeInTheDocument();
  });

  it("applies dashboard templates that combine layout and view intent", () => {
    const { container } = render(
      <DashboardClient data={dashboardData} projectName="Alpha Project" />,
    );

    fireEvent.click(screen.getByRole("button", { name: /plantilla de cartera|plantilla cartera/i }));

    expect(container.querySelector("[data-layout='compact']")).toBeInTheDocument();
    expect(screen.getByText("La plantilla de cartera sigue la carga de alertas en una vista más densa.")).toBeInTheDocument();
    expect(screen.getByText("Alerts 5")).toBeInTheDocument();
  });

  it("opens and closes category detail panels from score cards", () => {
    render(<DashboardClient data={dashboardData} projectName="Alpha Project" />);

    fireEvent.click(screen.getByRole("button", { name: /card scope 64/i }));
    expect(screen.getByText("Detalle de la puntuación de coherencia")).toBeInTheDocument();
    expect(screen.getByText("Detail SCOPE")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /close detail/i }));
    expect(screen.queryByText("Detail SCOPE")).not.toBeInTheDocument();
  });

  it("renders the empty state instead of the gauge when coherence_score is null", () => {
    const nullData = {
      ...dashboardData,
      coherence_score: null,
      global_score: null,
      score_reason: "insufficient_active_weight",
    };
    render(<DashboardClient data={nullData} projectName="Alpha Project" />);

    expect(screen.getByTestId("coherence-empty-state")).toBeInTheDocument();
    expect(screen.getByTestId("empty-state-cta")).toHaveAttribute(
      "href",
      "/projects/proj-1/documents",
    );
    expect(screen.queryByText(/gauge 0 \/ /i)).not.toBeInTheDocument();
  });

  it("never renders a fallback '0' score when coherence_score is null", () => {
    const nullData = {
      ...dashboardData,
      coherence_score: null,
      global_score: null,
    };
    const { container } = render(
      <DashboardClient data={nullData} projectName="Alpha Project" />,
    );
    // The gauge mock would render "Gauge 0 / 8" if the old `?? 0` fallback existed.
    expect(container.textContent).not.toMatch(/Gauge 0 \//);
  });

  it("withholds a stale backend score instead of presenting it as current", () => {
    render(
      <DashboardClient
        data={{ ...dashboardData, evaluation_is_stale: true, score_reason: "not_evaluated" }}
        projectName="Alpha Project"
      />,
    );

    expect(screen.getByTestId("coherence-empty-state")).toBeInTheDocument();
    expect(screen.queryByText(/gauge 86 \/ 8/i)).not.toBeInTheDocument();
  });

  it("exports the dashboard summary to PDF and Excel", () => {
    const popupDocument = {
      write: vi.fn(),
      close: vi.fn(),
    };
    const popupWindow = {
      document: popupDocument,
      focus: vi.fn(),
      print: vi.fn(),
    };
    const openSpy = vi.spyOn(window, "open").mockReturnValue(
      popupWindow as unknown as Window,
    );
    const createObjectUrlSpy = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:dashboard-export");
    const revokeObjectUrlSpy = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => undefined);
    const appendSpy = vi.spyOn(document.body, "appendChild");
    const removeSpy = vi.spyOn(document.body, "removeChild");
    const anchorClickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);

    render(<DashboardClient data={dashboardData} projectName="Alpha Project" />);

    fireEvent.click(screen.getByRole("button", { name: /exportar pdf/i }));

    expect(openSpy).toHaveBeenCalled();
    expect(popupDocument.write).toHaveBeenCalledWith(
      expect.stringContaining("Alpha Project"),
    );
    expect(popupWindow.print).toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /exportar excel/i }));

    expect(createObjectUrlSpy).toHaveBeenCalled();
    expect(anchorClickSpy).toHaveBeenCalled();
    expect(appendSpy).toHaveBeenCalled();
    expect(removeSpy).toHaveBeenCalled();
    expect(revokeObjectUrlSpy).toHaveBeenCalledWith("blob:dashboard-export");
  });

  // ADR-009 §18 null-safe rendering — Phase C (TASK-COH-V2-FRONTEND-003)
  describe("null-safe rendering of partial-coverage sub_scores", () => {
    const partialData = {
      ...dashboardData,
      coherence_score: null,
      global_score: null,
      score_reason: "insufficient_active_weight",
      sub_scores: {
        SCOPE: 90,
        BUDGET: null,
        LEGAL: null,
      },
    };

    it("sorts null sub_scores AFTER scored ones (no NaN collapse)", () => {
      render(<DashboardClient data={partialData} projectName="Partial Project" />);
      // catEntries feeds ScoreCard order; SCOPE (90) must appear before null cards.
      const cards = screen
        .getAllByRole("button")
        .filter((el) => /^(card|selected) /i.test(el.textContent ?? ""));
      const scopeIndex = cards.findIndex((b) =>
        /\bscope\b/i.test(b.textContent ?? ""),
      );
      const budgetIndex = cards.findIndex((b) =>
        /\bbudget\b/i.test(b.textContent ?? ""),
      );
      const legalIndex = cards.findIndex((b) =>
        /\blegal\b/i.test(b.textContent ?? ""),
      );
      expect(scopeIndex).toBeGreaterThanOrEqual(0);
      expect(budgetIndex).toBeGreaterThan(scopeIndex);
      expect(legalIndex).toBeGreaterThan(scopeIndex);
    });

    it("BreakdownChart receives null entries without NaN coercion in barData", () => {
      const { container } = render(
        <DashboardClient data={partialData} projectName="Partial Project" />,
      );
      // The DashboardClient passes ALL sub_scores to BreakdownChart (mocked
      // here echoes them). Assert NaN never leaks into the rendered tree.
      expect(container.textContent ?? "").not.toMatch(/NaN/);
      // Scoped category SCOPE still flows through; mock prints `SCOPE:90`.
      expect(container.textContent).toMatch(/Alcance:90/);
    });

    it("PDF export renders '—' for null sub_score, never '0' or 'null'", () => {
      const popupDocument = { write: vi.fn(), close: vi.fn() };
      const popupWindow = {
        document: popupDocument,
        focus: vi.fn(),
        print: vi.fn(),
      };
      vi.spyOn(window, "open").mockReturnValue(popupWindow as unknown as Window);
      render(<DashboardClient data={partialData} projectName="Partial Project" />);
      fireEvent.click(screen.getByRole("button", { name: /exportar pdf/i }));
      const html = popupDocument.write.mock.calls[0]?.[0] as string;
      // BUDGET / LEGAL must render as "—", not 0 or "null"
      expect(html).toMatch(/<td>—<\/td>/);
      expect(html).not.toMatch(/<td>0<\/td>/);
      expect(html).not.toMatch(/<td>null<\/td>/);
    });

    it("XLS export emits String '—' for null score, never Number 0", () => {
      vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:partial");
      vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
      vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(
        () => undefined,
      );
      let captured = "";
      const originalBlob = global.Blob;
      // @ts-expect-error — narrow capture for test only
      global.Blob = class extends originalBlob {
        constructor(parts: BlobPart[], opts?: BlobPropertyBag) {
          super(parts, opts);
          captured = parts.map(String).join("");
        }
      };
      try {
        render(
          <DashboardClient data={partialData} projectName="Partial Project" />,
        );
        fireEvent.click(screen.getByRole("button", { name: /exportar excel/i }));
        expect(captured).toMatch(/<Data ss:Type="String">—<\/Data>/);
        // The null-score row must NOT emit ss:Type="Number" with 0.
        expect(captured).not.toMatch(/<Data ss:Type="Number">0<\/Data>/);
      } finally {
        global.Blob = originalBlob;
      }
    });
  });

  describe("#714 trusted vs projected", () => {
    const pendingData = {
      ...dashboardData,
      trusted_score: 86,
      projected_score: 61,
      projected_delta: -25,
      pending_review_count: 3,
      projection_score_version: "coherence-v1" as const,
      projection_status: "provisional" as const,
    };

    it("keeps the trusted gauge and adds a provisional projection panel", () => {
      render(<DashboardClient data={pendingData} projectName="North Tower" />);
      expect(screen.getByText("Gauge 86 / 8")).toBeInTheDocument();
      expect(screen.getByTestId("coherence-trusted-score")).toHaveTextContent("86");
      expect(screen.getByTestId("coherence-projected-score")).toHaveTextContent("61");
      expect(screen.getByTestId("coherence-projected-delta")).toHaveTextContent("−25");
      expect(screen.getByTestId("coherence-pending-count")).toHaveTextContent("3");
    });

    it("exports the TRUSTED score only, never the projection", () => {
      const popupDocument = { write: vi.fn(), close: vi.fn() };
      vi.spyOn(window, "open").mockReturnValue({
        document: popupDocument,
        focus: vi.fn(),
        print: vi.fn(),
      } as unknown as Window);
      render(<DashboardClient data={pendingData} projectName="North Tower" />);
      fireEvent.click(screen.getByRole("button", { name: /exportar pdf/i }));
      const html = popupDocument.write.mock.calls[0]?.[0] as string;
      expect(html).toMatch(/Puntuación de coherencia<\/div>\s*<div class="value">86</);
      expect(html).not.toMatch(/61/);
      expect(html).not.toMatch(/projected/i);
    });
  });
});
