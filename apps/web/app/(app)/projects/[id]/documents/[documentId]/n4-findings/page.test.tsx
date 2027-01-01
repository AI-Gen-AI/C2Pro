import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@/src/tests/test-utils";
import { englishFindings } from "@/src/tests/english-sweep";

const { apiGet, useParams } = vi.hoisted(() => ({
  apiGet: vi.fn(),
  useParams: vi.fn(() => ({ id: "project-synthetic", documentId: "document-synthetic" })),
}));

vi.mock("next/navigation", () => ({ useParams }));
vi.mock("@/lib/api/client", () => ({ apiClient: { get: apiGet } }));

import N4FindingsPage from "./page";

const proposed = (index: number, exact = true, extra: Record<string, unknown> = {}) => ({
  finding_key: "partial-" + index,
  window_ordinal: index % 2,
  title: "Riesgo parcial " + index,
  interpretation: "Análisis de la IA " + index + ". Más contexto del análisis.",
  clause_ref: "2.5",
  source_quote: exact ? "Texto literal " + index : "Candidato sin verificar",
  n2_quote_status: exact ? "N2_EXACT_MATCH" : "NOT_LOCATED",
  severity: "UNASSESSED",
  severity_status: "PROPOSED_UNVALIDATED",
  severity_proposed: ["CRITICAL", "HIGH", "MEDIUM", "LOW"][index % 4],
  dimension: "SCHEDULE",
  consequences: "Penalización " + index,
  page_start: index === 0 ? 12 : null,
  page_end: index === 0 ? 12 : null,
  page_status: index === 0 ? "PAGE_LOCATED" : "PAGE_UNRESOLVED",
  original_pdf_quote_status: "UNVERIFIED",
  ...extra,
});

const response = (windows?: unknown[]) => ({
  status: "PARTIAL_UNASSESSED",
  run_id: "00000000-0000-4000-8000-000000000001",
  document_revision_id: "00000000-0000-4000-8000-000000000002",
  total_findings: 4,
  coverage: {
    total: 3, windows_with_result: 2, examined: 2, blocked: 1,
    windows: windows ?? [
      { ordinal: 0, status: "EXAMINED", blocked_reason: null, unresolved_refs: [], has_result: true },
      { ordinal: 1, status: "EXAMINED", blocked_reason: null, unresolved_refs: [], has_result: true },
      { ordinal: 2, status: "BLOCKED", blocked_reason: "MODEL_DID_NOT_EXAMINE_WINDOW", blocked_detail: "N4RunIncomplete",
        unresolved_refs: [], has_result: false },
    ],
  },
  findings: [proposed(0), proposed(1, false), proposed(2), proposed(3)],
});

const rows = () => screen.getAllByTestId(/^risk-row-/);

describe("Resultados parciales (read-only register)", () => {
  beforeEach(() => {
    apiGet.mockReset();
    useParams.mockReturnValue({ id: "project-synthetic", documentId: "document-synthetic" });
  });
  afterEach(() => vi.clearAllMocks());

  it("shows the incomplete-analysis banner and lists the sections that were not reviewed", async () => {
    apiGet.mockResolvedValue({ data: response() });
    render(<N4FindingsPage />);
    expect(await screen.findByTestId("n4-banner")).toHaveTextContent(
      "Análisis incompleto: la IA no revisó todas las secciones del contrato. Estos hallazgos son parciales y no se han guardado como alertas.");
    expect(screen.getByTestId("n4-coverage-counts")).toHaveTextContent("2 de 3 secciones revisadas por la IA.");
    const missing = screen.getByTestId("n4-unresolved");
    expect(missing).toHaveTextContent("Secciones sin revisar:");
    expect(missing).toHaveTextContent("Sección 3 de 3 (la IA no llegó a examinar esta sección)");
    expect(missing).not.toHaveTextContent("MODEL_DID_NOT_EXAMINE_WINDOW");
    expect(apiGet).toHaveBeenCalledWith(
      "/projects/project-synthetic/documents/document-synthetic/n4-findings",
      { params: { offset: 0, limit: 100 } },
    );
  });

  it("maps the findings to register rows with proposed severity, page and no decision buttons or PDF links", async () => {
    apiGet.mockResolvedValue({ data: response() });
    render(<N4FindingsPage />);
    expect(await screen.findAllByTestId(/^risk-row-/)).toHaveLength(4);
    expect(screen.getByTestId("n4-total")).toHaveTextContent("4 hallazgos parciales");
    const first = rows()[0];
    expect(first).toHaveTextContent("Crítica");
    expect(first).toHaveTextContent("Riesgo parcial 0");
    expect(first).toHaveTextContent("12");
    expect(first).toHaveTextContent("Propuesto por IA");
    expect(first).not.toHaveTextContent("Requiere tu decisión");
    expect(screen.queryByRole("button", { name: /^Confirmar|^No procede/ })).toBeNull();
    expect(screen.queryByRole("link", { name: /Ver en el PDF/ })).toBeNull();
    expect(screen.queryByLabelText("Estado")).toBeNull();
  });

  it("keeps the literal quote apart from the AI explanation and never upgrades it to a verified PDF quote", async () => {
    apiGet.mockResolvedValue({ data: response() });
    render(<N4FindingsPage />);
    await screen.findAllByTestId(/^risk-row-/);
    fireEvent.click(screen.getByRole("button", { name: "Cita: Riesgo parcial 0" }));
    const quotes = screen.getByTestId("risk-quotes-partial-0");
    expect(quotes).toHaveTextContent("«Texto literal 0»");
    expect(quotes).toHaveTextContent("Cita encontrada en el texto · página por confirmar");
    expect(quotes).not.toHaveTextContent("Análisis de la IA");
    expect(quotes.querySelector("a")).toBeNull();
    fireEvent.click(screen.getByTestId("risk-title-partial-0"));
    const explain = screen.getByTestId("risk-explain-partial-0");
    expect(explain).toHaveTextContent("Análisis de la IA 0.");
    expect(explain).toHaveTextContent("Consecuencias (estimación de la IA): Penalización 0");
    expect(explain).toHaveTextContent("Referencia contractual: 2.5");
    expect(explain).not.toHaveTextContent("Texto literal");
  });

  it("a finding without a located quote has no quote to open and says so", async () => {
    apiGet.mockResolvedValue({ data: response() });
    render(<N4FindingsPage />);
    await screen.findAllByTestId(/^risk-row-/);
    expect(screen.getByRole("button", { name: "Cita: Riesgo parcial 1" })).toBeDisabled();
    fireEvent.click(screen.getByTestId("risk-title-partial-1"));
    expect(screen.getByTestId("risk-explain-partial-1")).toHaveTextContent("No se localizó una cita literal");
  });

  it("filters the partial register like any other", async () => {
    apiGet.mockResolvedValue({ data: response() });
    render(<N4FindingsPage />);
    await screen.findAllByTestId(/^risk-row-/);
    fireEvent.click(screen.getByTestId("risk-chip-ALTA"));
    expect(rows()).toHaveLength(1);
    expect(within(rows()[0]).getByTestId("risk-title-partial-1")).toBeInTheDocument();
  });

  it("with an inconsistent inventory it says coverage is unknown instead of counting", async () => {
    const data = response();
    data.coverage.examined = 9;
    apiGet.mockResolvedValue({ data });
    render(<N4FindingsPage />);
    expect(await screen.findByTestId("n4-coverage-unknown")).toHaveTextContent("No se puede determinar qué secciones se revisaron");
    expect(screen.queryByTestId("n4-unresolved")).toBeNull();
    expect(screen.getByTestId("n4-banner")).toBeInTheDocument();
  });

  it("explains a human-waived section and unresolved references in Spanish", async () => {
    apiGet.mockResolvedValue({ data: response([
      { ordinal: 0, status: "BLOCKED", blocked_reason: "HUMAN_WAIVED_GAP", unresolved_refs: [], has_result: false },
      { ordinal: 1, status: "BLOCKED", blocked_reason: "REFERENCES_UNRESOLVED", unresolved_refs: ["Anexo C"], has_result: true },
      { ordinal: 2, status: "EXAMINED", blocked_reason: null, unresolved_refs: [], has_result: true },
    ]) });
    const data = response([
      { ordinal: 0, status: "BLOCKED", blocked_reason: "HUMAN_WAIVED_GAP", unresolved_refs: [], has_result: false },
      { ordinal: 1, status: "BLOCKED", blocked_reason: "REFERENCES_UNRESOLVED", unresolved_refs: ["Anexo C"], has_result: true },
      { ordinal: 2, status: "EXAMINED", blocked_reason: null, unresolved_refs: [], has_result: true },
    ]);
    data.coverage.examined = 1; data.coverage.blocked = 2; data.coverage.windows_with_result = 2;
    apiGet.mockResolvedValue({ data });
    render(<N4FindingsPage />);
    const missing = await screen.findByTestId("n4-unresolved");
    expect(missing).toHaveTextContent("dispensada por una persona; no examinada por la IA");
    expect(missing).toHaveTextContent("referencias a otros documentos sin resolver: Anexo C");
  });

  it("does not present absent results as zero risk, and fails closed on an error", async () => {
    apiGet.mockResolvedValueOnce({ data: { status: "RESULTS_NOT_AVAILABLE", total_findings: null, findings: [], coverage: null } });
    const first = render(<N4FindingsPage />);
    expect(await screen.findByTestId("n4-not-run")).toHaveTextContent("Esto no significa que no haya riesgos");
    first.unmount();
    apiGet.mockRejectedValueOnce(new Error("403"));
    render(<N4FindingsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("No se pueden mostrar los hallazgos");
  });

  it("pages through the findings", async () => {
    const data = { ...response(), total_findings: 150 };
    apiGet.mockResolvedValue({ data });
    render(<N4FindingsPage />);
    await screen.findAllByTestId(/^risk-row-/);
    fireEvent.click(screen.getByRole("button", { name: "Siguiente" }));
    await screen.findAllByTestId(/^risk-row-/);
    expect(apiGet).toHaveBeenLastCalledWith(expect.any(String), { params: { offset: 100, limit: 100 } });
  });

  it("has no English text", async () => {
    apiGet.mockResolvedValue({ data: response() });
    const view = render(<N4FindingsPage />);
    await screen.findAllByTestId(/^risk-row-/);
    expect(englishFindings(view.container)).toEqual([]);
  });
});
