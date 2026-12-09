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
    findingCount: findings.length, integrity: "ok", coverageStatus: "COMPLETE",
  };
}

function render(r: PilotReport | null = report(), extra: { noAnalysis?: boolean } = {}) {
  return renderWithProviders(
    <ReviewReport projectId="p1" report={r} isLoading={false} error={null} noAnalysis={Boolean(extra.noAnalysis)} />,
  );
}

afterEach(cleanup);

describe("ReviewReport", () => {
  it("reports unexamined pages even if no contractual risk was found", () => {
    render({ ...report([]), coverageStatus: "COMPLETE_WITH_GAPS", sectionCoverage: [
      { pageStart: 1, pageEnd: 39, status: "EXAMINED" },
      { pageStart: 40, pageEnd: 40, status: "NOT_EXAMINED" },
      { pageStart: 41, pageEnd: 74, status: "EXAMINED" },
    ], unexaminedControls: ["EPC-02"] });
    expect(screen.getByTestId("report-partial-coverage")).toHaveTextContent("Páginas no examinadas: 40");
    expect(screen.getByTestId("report-partial-coverage")).toHaveTextContent("EPC-02");
    expect(screen.getByTestId("report-no-findings")).toHaveTextContent("en las partes examinadas");
  });

  it.each(["COMPLETE_WITH_GAPS", "UNKNOWN"] as const)("never presents %s without inventory as complete", (coverageStatus) => {
    render({ ...report([]), coverageStatus, sectionCoverage: undefined, unexaminedControls: [] });
    expect(screen.getByTestId("report-partial-coverage")).toHaveTextContent("inventario completo de páginas");
    expect(screen.getByTestId("report-no-findings")).not.toHaveTextContent("Análisis completado sin hallazgos propuestos");
    expect(screen.getByTestId("report-partial-coverage")).toHaveTextContent("Revisión manual pendiente");
  });

  it("distinguishes historical runs without inventing full coverage or a new gate", () => {
    render({ ...report([]), coverageStatus: "LEGACY" });
    expect(screen.getByTestId("report-legacy-coverage")).toHaveTextContent("Resultado histórico");
    expect(screen.queryByTestId("report-partial-coverage")).toBeNull();
    expect(screen.getByTestId("report-no-findings")).not.toHaveTextContent("Análisis completado sin hallazgos propuestos");
  });

  it("shows the KPI strip, the contract and a Spanish date", () => {
    render();
    expect(screen.getByTestId("report-count-CRITICA")).toHaveTextContent("1");
    expect(screen.getByTestId("report-count-CRITICA")).toHaveTextContent("Críticos");
    expect(screen.getByTestId("report-count-ALTA")).toHaveTextContent("5");
    expect(screen.getByTestId("report-count-ALTA")).toHaveTextContent("Altos");
    expect(screen.getByTestId("report-decisions")).toHaveTextContent("1");
    expect(screen.getByTestId("report-decisions")).toHaveTextContent("Pendientes de tu decisión");
    expect(screen.getByTestId("report-confirmed")).toHaveTextContent("Confirmados por ti");
    expect(screen.getByTestId("report-auto-accepted")).toHaveTextContent("Aceptados por C2Pro");
    expect(screen.getByTestId("report-dismissed")).toHaveTextContent("No proceden");
    expect(screen.getByTestId("report-meta")).toHaveTextContent("Contrato: contrato.pdf · 8 de diciembre de 2026");
  });

  it("shows a phase badge only when the project exposes a recognised phase", () => {
    renderWithProviders(
      <ReviewReport projectId="p1" report={report()} isLoading={false} error={null} noAnalysis={false} phase="NEGOCIACION" />,
    );
    expect(screen.getByTestId("report-phase")).toHaveTextContent("Fase: Negociación pre-firma");
    cleanup();
    render();
    expect(screen.queryByTestId("report-phase")).toBeNull();
  });

  it("offers the PDF and Word downloads of the selected revision only for a selective (B1) report", () => {
    render();
    expect(screen.getByRole("button", { name: "Descargar informe (PDF)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Descargar informe (Word)" })).toBeInTheDocument();
    cleanup();
    render({ ...report(), selective: false, revisionId: null });
    expect(screen.queryByTestId("report-export")).not.toBeInTheDocument();
  });

  it("lists the first five CRITICA/ALTA as a risk register table, with a link to all findings", () => {
    render();
    const table = within(screen.getByTestId("report-top-list")).getByRole("table");
    const rows = within(table).getAllByTestId(/^risk-row-/);
    expect(rows).toHaveLength(5);
    expect(rows[0]).toHaveTextContent("Título 0");
    expect(rows[0]).toHaveTextContent("Crítica");
    expect(rows[0]).toHaveTextContent("EPC-05");
    expect(rows[0]).toHaveTextContent("Penalizaciones por demora");
    expect(rows[0]).toHaveTextContent("Requiere tu decisión");
    expect(within(table).queryByText("Título 3")).not.toBeInTheDocument();
    expect(screen.getByTestId("report-all-link")).toHaveTextContent("Ver todos los hallazgos (8)");
    expect(screen.getByTestId("report-all-link").getAttribute("href")).toBe("/projects/p1/alerts");
  });

  it("replaces the 20-control table with a one-line summary that links to the facet", () => {
    render();
    expect(screen.queryByTestId("report-controls")).toBeNull();
    const summary = screen.getByTestId("report-controls-summary");
    expect(summary).toHaveTextContent("20 controles: 1 con riesgo · 1 ausentes · 1 tratados · 17 sin conclusión");
    expect(within(summary).getByRole("link").getAttribute("href")).toBe("/projects/p1/alerts#controles-epc");
  });

  it("with a completed analysis and zero findings it still shows the explicit Sin hallazgos state and the summary", () => {
    render({ ...report([]), findingCount: 0 });
    expect(screen.getByTestId("report-no-findings")).toHaveTextContent("sin hallazgos propuestos");
    expect(screen.queryByTestId("report-empty")).toBeNull();
    expect(screen.getByTestId("report-controls-summary")).toHaveTextContent("1 ausentes");
  });

  it("warns instead of trusting the totals when the list does not reconcile with the analysis", () => {
    render({ ...report(), findingCount: 38, integrity: "mismatch" });
    expect(screen.getByTestId("report-integrity")).toHaveTextContent("Resultados incompletos");
    cleanup();
    render({ ...report([]), integrity: "mismatch" });
    expect(screen.queryByTestId("report-no-findings")).toBeNull();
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

  it("distinguishes confirmed by you, accepted by C2Pro, dismissed and pending, and shows the AI notice", () => {
    const auto = { ...finding(1, "HIGH", "EPC-02"), decision: "CONFIRMED", acceptanceSource: "AUTO_C2PRO" as const };
    const human = { ...finding(2, "HIGH", "EPC-03"), decision: "CONFIRMED", acceptanceSource: "HUMAN" as const };
    const dismissed = { ...finding(3, "LOW", "EPC-04"), decision: "REJECTED" };
    render(report([finding(0, "CRITICAL", "EPC-05"), auto, human, dismissed]));
    expect(screen.getByTestId("report-decisions")).toHaveTextContent("1");
    expect(screen.getByTestId("report-confirmed")).toHaveTextContent("1");
    expect(screen.getByTestId("report-auto-accepted")).toHaveTextContent("1");
    expect(screen.getByTestId("report-dismissed")).toHaveTextContent("1");
    expect(screen.getByTestId("report-decision-line")).toHaveTextContent(
      "1 confirmados por ti · 1 aceptados por C2Pro · 1 no proceden · 1 pendientes de tu decisión");
    expect(screen.getByTestId("ai-notice")).toHaveTextContent(
      "C2Pro usa IA y puede cometer errores: comprueba las citas antes de decidir.");
    // Auto-accepted findings are active risks: they stay in the top list with their own status.
    expect(screen.getByTestId(`risk-status-${auto.id}`)).toHaveTextContent("Aceptado por C2Pro");
    expect(screen.getByTestId(`risk-status-${human.id}`)).toHaveTextContent("Confirmado");
  });

  it("prefers the counts the server published over a client derivation", () => {
    render({ ...report(), decisionCounts: { confirmedHuman: 3, acceptedAuto: 30, dismissed: 2, pendingDecision: 4 } });
    expect(screen.getByTestId("report-decision-line")).toHaveTextContent(
      "3 confirmados por ti · 30 aceptados por C2Pro · 2 no proceden · 4 pendientes de tu decisión");
  });
});
