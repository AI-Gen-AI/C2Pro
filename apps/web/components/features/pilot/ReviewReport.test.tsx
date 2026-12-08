import { cleanup } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { renderWithProviders, screen, within } from "@/src/tests/test-utils";
import type { ReviewFindingResponse } from "@/lib/api/generated/models";
import { normalizeFinding } from "@/lib/pilot-review/findings";
import type { PilotReport } from "@/lib/pilot-review/use-pilot-findings";
import { ReviewReport } from "./ReviewReport";
import { englishFindings } from "@/src/tests/english-sweep";

function finding(ordinal: number, severity: string, control: string, extra: Record<string, unknown> = {}) {
  return normalizeFinding({
    ordinal,
    source_item_id: `i${ordinal}`,
    finding_id: `f${ordinal}`,
    risk: {
      title: `Título ${ordinal}`,
      description: `Resumen ${ordinal}. Detalle largo.`,
      severity_proposed: severity,
      severity_status: "PROPOSED_UNVALIDATED",
      finding_type: "RIESGO",
      epc_control_id: control,
      negotiation_ask: `Pedir ${ordinal}`,
      verification_citations: [
        { text: `cita ${ordinal}`, status: "VERIFIED_EXACT", claimed_page: ordinal, actual_page: ordinal, original_spans: [] },
      ],
      ...extra,
    },
    current: null,
    history: [],
  } as unknown as ReviewFindingResponse);
}

const COVERAGE = Array.from({ length: 20 }, (_, i) => ({
  controlId: `EPC-${String(i + 1).padStart(2, "0")}`,
  status: i === 1 ? "AUSENTE" : i === 3 ? "CON_RIESGO" : i === 2 ? "CUBIERTO" : "NO_EVALUADO",
}));

function report(findings = [
  finding(0, "CRITICAL", "EPC-05"),
  finding(1, "HIGH", "EPC-02"),
  finding(2, "HIGH", "EPC-02", { finding_type: "AUSENCIA" }),
  finding(3, "MEDIUM", "EPC-04"),
  finding(4, "LOW", "EPC-04"),
  finding(5, "HIGH", "EPC-07"),
  finding(6, "HIGH", "EPC-08"),
  finding(7, "HIGH", "EPC-09"),
]): PilotReport {
  return {
    source: "alerts", row: null, rowId: null, documentId: "doc-1", documentName: "contrato.pdf",
    createdAt: "2026-12-08T10:00:00Z", findings, coverage: COVERAGE, revisionId: "rev-1", selective: true,
    findingCount: findings.length, integrity: "ok",
  };
}

function render(r: PilotReport | null = report(), extra: { noAnalysis?: boolean } = {}) {
  return renderWithProviders(
    <ReviewReport projectId="p1" report={r} isLoading={false} error={null} noAnalysis={Boolean(extra.noAnalysis)} />,
  );
}

afterEach(cleanup);

describe("ReviewReport", () => {
  it("shows counts by severity, decisions, document and a Spanish date", () => {
    render();
    expect(screen.getByTestId("report-count-CRITICA")).toHaveTextContent("Crítica: 1");
    expect(screen.getByTestId("report-count-ALTA")).toHaveTextContent("Alta: 5");
    expect(screen.getByTestId("report-count-MEDIA")).toHaveTextContent("Media: 1");
    expect(screen.getByTestId("report-count-BAJA")).toHaveTextContent("Baja: 1");
    expect(screen.getByTestId("report-decisions")).toHaveTextContent("1 hallazgo requiere tu decisión");
    expect(screen.getByTestId("report-meta")).toHaveTextContent("Documento: contrato.pdf · 8 de diciembre de 2026");
  });

  it("offers the PDF and Word downloads of the selected revision only for a selective (B1) report", () => {
    render();
    expect(screen.getByRole("button", { name: "Descargar informe (PDF)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Descargar informe (Word)" })).toBeInTheDocument();
    cleanup();
    render({ ...report(), selective: false, revisionId: null });
    expect(screen.queryByTestId("report-export")).not.toBeInTheDocument();
  });

  it("lists the first five CRITICA/ALTA with control, one line and what to ask", () => {
    render();
    const top = screen.getByTestId("report-top-list");
    const items = within(top).getAllByRole("listitem");
    expect(items).toHaveLength(5);
    expect(items[0]).toHaveTextContent("Título 0");
    expect(items[0]).toHaveTextContent("Penalizaciones por demora (EPC-05)");
    expect(items[0]).toHaveTextContent("Qué pedir: Pedir 0");
    expect(items[0]).toHaveTextContent("Propuesto por IA · pendiente de confirmar");
    expect(within(top).queryByText("Título 3")).not.toBeInTheDocument();
  });

  it("renders the 20 controls with state and count", () => {
    render();
    expect(screen.getByTestId("report-controls").querySelectorAll("tbody tr")).toHaveLength(20);
    expect(screen.getByTestId("report-control-EPC-02")).toHaveTextContent("Ausente");
    expect(screen.getByTestId("report-control-EPC-04")).toHaveTextContent("Con riesgo");
    expect(screen.getByTestId("report-control-EPC-04")).toHaveTextContent("2");
    expect(screen.getByTestId("report-control-EPC-01")).toHaveTextContent("No evaluado");
    expect(screen.getByTestId("report-control-EPC-03")).toHaveTextContent("Cubierto");
  });

  it("with a completed analysis and zero findings it still shows the 20 controls and an explicit Sin hallazgos state", () => {
    render({ ...report([]), findingCount: 0 });
    expect(screen.getByTestId("report-no-findings")).toHaveTextContent("sin hallazgos propuestos");
    expect(screen.queryByTestId("report-empty")).toBeNull();
    expect(screen.getByTestId("report-controls").querySelectorAll("tbody tr")).toHaveLength(20);
    expect(screen.getByTestId("report-control-EPC-02")).toHaveTextContent("Ausente");
    expect(screen.getByTestId("report-control-EPC-02")).toHaveTextContent("0");
  });

  it("warns instead of trusting the totals when the list does not reconcile with the analysis", () => {
    render({ ...report(), findingCount: 38, integrity: "mismatch" });
    expect(screen.getByTestId("report-integrity")).toHaveTextContent("Resultados incompletos");
    cleanup();
    render({ ...report([]), integrity: "mismatch" });
    expect(screen.queryByTestId("report-no-findings")).toBeNull();
  });

  it("lists every finding grouped by control with quote, page and verification status", () => {
    render();
    const group = screen.getByTestId("report-group-EPC-02");
    expect(within(group).getByTestId("report-quote-1-0")).toHaveTextContent("«cita 1»");
    expect(within(group).getByTestId("report-quote-1-0")).toHaveTextContent("pág. 1");
    expect(within(group).getByTestId("report-quote-1-0")).toHaveTextContent("Cita localizada en el documento");
    expect(within(group).getByText("Ausencia")).toBeInTheDocument();
    const link = within(group).getAllByRole("link", { name: "Ver en el documento" })[0];
    expect(link.getAttribute("href")).toContain("/projects/p1/evidence?documentId=doc-1&page=1&finding=f1&q=0");
    expect(link.getAttribute("href")).not.toContain("quote=");
  });

  it("explains the empty state", () => {
    render(null, { noAnalysis: true });
    expect(screen.getByTestId("report-empty")).toHaveTextContent("Análisis sin resultados disponibles todavía");
  });
});

describe("ReviewReport — language sweep (data, empty, loading and error states)", () => {
  it("shows no English text or raw codes in any state", () => {
    const data = render();
    expect(englishFindings(data.container)).toEqual([]);
    cleanup();
    const empty = render(null, { noAnalysis: true });
    expect(englishFindings(empty.container)).toEqual([]);
    cleanup();
    const loading = renderWithProviders(
      <ReviewReport projectId="p1" report={null} isLoading error={null} noAnalysis={false} />,
    );
    expect(englishFindings(loading.container)).toEqual([]);
    cleanup();
    const failed = renderWithProviders(
      <ReviewReport projectId="p1" report={null} isLoading={false} error={new Error("Connection refused")} noAnalysis={false} />,
    );
    expect(englishFindings(failed.container)).toEqual([]);
    expect(failed.container.textContent).not.toContain("Connection refused");
  });
});
