import { cleanup, fireEvent, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders, screen, within } from "@/src/tests/test-utils";
import type { ReviewFindingResponse } from "@/lib/api/generated/models";
import { normalizeFinding, type PilotFinding } from "@/lib/pilot-review/findings";
import type { PilotReport } from "@/lib/pilot-review/use-pilot-findings";
import { AlertsRegister } from "./AlertsRegister";
import { DocumentQuotesList } from "./DocumentQuotesList";
import { SelectiveReview } from "./SelectiveReview";

const decide = vi.hoisted(() => vi.fn().mockResolvedValue(undefined));
vi.mock("@/lib/pilot-review/use-finding-decision", () => ({
  useFindingDecision: () => decide,
  REASON_REQUIRED_MESSAGE: "Escribe el motivo para registrar «No procede».",
}));

function finding(ordinal: number, severity: string, control: string, extra: Record<string, unknown> = {}): PilotFinding {
  return normalizeFinding({
    ordinal,
    source_item_id: `i${ordinal}`,
    finding_id: `f${ordinal}`,
    risk: {
      title: `Título ${ordinal}`,
      description: `Explicación ${ordinal}`,
      severity_proposed: severity,
      severity_status: "PROPOSED_UNVALIDATED",
      finding_type: "RIESGO",
      epc_control_id: control,
      negotiation_ask: `Pedir ${ordinal}`,
      verification_citations: [
        { text: `cita ${ordinal}`, status: "VERIFIED_EXACT", claimed_page: 20 - ordinal, actual_page: 20 - ordinal, original_spans: [] },
      ],
      ...extra,
    },
    current: null,
    history: [],
  } as unknown as ReviewFindingResponse);
}

const FINDINGS = [
  finding(0, "CRITICAL", "EPC-05"),
  finding(1, "MEDIUM", "EPC-04"),
  finding(2, "LOW", "EPC-04"),
  finding(3, "HIGH", "EPC-02", { finding_type: "INCOHERENCIA" }),
];

const COVERAGE = Array.from({ length: 20 }, (_, i) => ({
  controlId: `EPC-${String(i + 1).padStart(2, "0")}`,
  status: i === 1 ? "AUSENTE" : i === 3 ? "CON_RIESGO" : i === 2 ? "CUBIERTO" : "NO_EVALUADO",
}));

function report(findings = FINDINGS): PilotReport {
  return {
    source: "alerts", row: null, rowId: null, documentId: "doc-1", documentName: "contrato.pdf",
    createdAt: "2026-12-08T10:00:00Z", findings, coverage: COVERAGE, revisionId: "rev-1", selective: true,
    findingCount: findings.length, integrity: "ok",
  };
}

const titles = () => screen.getAllByTestId(/^risk-row-/).map((row) => within(row).getByTestId(/^risk-title-/).textContent);

afterEach(() => {
  cleanup();
  decide.mockClear();
});

describe("Alertas: Controles EPC facet", () => {
  it("lists the 20 controls with buyer-facing states, tooltips and counts", () => {
    renderWithProviders(<AlertsRegister projectId="p1" report={report()} />);
    expect(screen.getByTestId("controls-facet").querySelectorAll("li")).toHaveLength(20);
    expect(screen.getByTestId("facet-state-EPC-02")).toHaveTextContent("Ausente en el contrato");
    expect(screen.getByTestId("facet-state-EPC-04")).toHaveTextContent("Con riesgo");
    expect(screen.getByTestId("facet-state-EPC-03")).toHaveTextContent("Tratado sin riesgos detectados");
    expect(screen.getByTestId("facet-state-EPC-01")).toHaveTextContent("Sin conclusión del análisis");
    expect(screen.getByTestId("facet-state-EPC-01")).toHaveAttribute(
      "title", "La IA no ha podido concluir sobre este control; revísalo tú.");
    expect(screen.getByTestId("facet-control-EPC-04")).toHaveTextContent("2");
    expect(screen.getByTestId("controls-facet")).not.toHaveTextContent("No evaluado");
  });

  it("filters the register by the clicked control and clears it on a second click", () => {
    renderWithProviders(<AlertsRegister projectId="p1" report={report()} />);
    expect(titles()).toHaveLength(4);
    fireEvent.click(screen.getByTestId("facet-control-EPC-04"));
    expect(titles()).toEqual(["Título 1", "Título 2"]);
    expect(screen.getByLabelText("Control EPC")).toHaveValue("EPC-04");
    fireEvent.click(screen.getByTestId("facet-control-EPC-04"));
    expect(titles()).toHaveLength(4);
  });

  it("collapses", () => {
    renderWithProviders(<AlertsRegister projectId="p1" report={report()} />);
    fireEvent.click(screen.getByTestId("controls-facet-toggle"));
    expect(screen.queryByTestId("facet-control-EPC-01")).toBeNull();
  });
});

describe("Revisión: tabs", () => {
  it("opens on «Requieren tu decisión (N)» and switches to «Todos (M)»", () => {
    renderWithProviders(<SelectiveReview projectId="p1" report={report()} />);
    expect(screen.getByTestId("selective-review-help")).toHaveTextContent(
      "Solo los críticos, las discrepancias y las citas sin verificar necesitan tu decisión. El resto lo acepta C2Pro automáticamente");
    expect(screen.getByTestId("ai-notice")).toHaveTextContent(
      "C2Pro usa IA y puede cometer errores: comprueba las citas antes de decidir.");
    expect(screen.getByRole("tab", { name: "Requieren tu decisión (2)" })).toHaveAttribute("aria-selected", "true");
    expect(titles()).toEqual(["Título 0", "Título 3"]);
    fireEvent.click(screen.getByRole("tab", { name: "Todos (4)" }));
    expect(titles()).toHaveLength(4);
    expect(screen.getByRole("tab", { name: "Todos (4)" })).toHaveAttribute("aria-selected", "true");
  });

  it("decides a non-gated row from the Todos tab through the decision hook", async () => {
    renderWithProviders(<SelectiveReview projectId="p1" report={report()} />);
    fireEvent.click(screen.getByRole("tab", { name: "Todos (4)" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirmar: Título 2" }));
    await waitFor(() => expect(decide).toHaveBeenCalledWith(expect.objectContaining({ title: "Título 2" }), "CONFIRMED", ""));
  });

  it("shows an explicit empty state when nothing is left to decide", () => {
    const decided = FINDINGS.map((f) => ({ ...f, decision: "CONFIRMED" as const }));
    renderWithProviders(<SelectiveReview projectId="p1" report={report(decided)} />);
    expect(screen.getByRole("tab", { name: "Requieren tu decisión (0)" })).toBeInTheDocument();
    expect(screen.getByTestId("review-risk-register-empty")).toHaveTextContent("No queda ningún hallazgo por decidir.");
  });
});

describe("Evidencia: Citas de este documento", () => {
  it("lists each quote by page with the finding title and severity, linking by ids only", () => {
    renderWithProviders(<DocumentQuotesList projectId="p1" documentId="doc-1" findings={FINDINGS} activeFindingId={FINDINGS[3].id} />);
    const items = screen.getAllByTestId(/^document-finding-/);
    expect(items).toHaveLength(4);
    // sorted by page: ordinal 3 (pág. 17) first
    expect(items[0]).toHaveTextContent("Pág. 17");
    expect(items[0]).toHaveTextContent("Título 3");
    expect(items[0]).toHaveTextContent("Alta");
    expect(items[0]).toHaveAttribute("aria-current", "true");
    const href = items[0].getAttribute("href") ?? "";
    expect(href).toContain("/projects/p1/evidence?documentId=doc-1&page=17&finding=");
    expect(href).not.toContain("cita");
    expect(screen.getByTestId("document-quotes")).toHaveTextContent("Citas de este documento (4)");
  });

  it("groups a finding quoted on several pages into one row with its page list and per-quote links", () => {
    const base = FINDINGS[1];
    const quote = (page: number | null, text: string) => ({ ...base.quotes[0], page, text });
    const multi = { ...base, quotes: [quote(6, "primera"), quote(5, "segunda"), quote(6, "tercera")] };
    renderWithProviders(<DocumentQuotesList projectId="p1" documentId="doc-1" findings={[FINDINGS[3], multi]} />);
    // One row per finding (2), not one per quote (4).
    const rows = screen.getAllByTestId(/^document-finding-/);
    expect(rows).toHaveLength(2);
    expect(screen.getByTestId("document-quotes")).toHaveTextContent("Citas de este documento (4)");
    const row = screen.getByTestId(`document-finding-${multi.id}`);
    expect(row).toHaveTextContent("Pág. 5, 6");
    // The row goes to the FIRST quote (index 0, page 6) ...
    const href = row.getAttribute("href") ?? "";
    expect(href).toContain("page=6");
    expect(href).toContain("q=0");
    // ... and every quote stays selectable inside it.
    const quotes = [0, 1, 2].map((index) => screen.getByTestId(`document-quote-${multi.id}-${index}`));
    expect(quotes.map((link) => link.textContent)).toEqual(["Cita 1 · pág. 6", "Cita 2 · pág. 5", "Cita 3 · pág. 6"]);
    expect(quotes[1].getAttribute("href")).toContain("page=5");
    expect(quotes[1].getAttribute("href")).toContain("q=1");
    // A single-quote finding has no per-quote links.
    expect(screen.queryByTestId(`document-quote-${FINDINGS[3].id}-0`)).toBeNull();
  });

  it("says so when the document has no quotes", () => {
    renderWithProviders(<DocumentQuotesList projectId="p1" documentId="doc-1" findings={[]} />);
    expect(screen.getByTestId("document-quotes")).toHaveTextContent("no tiene citas");
  });
});

describe("ADR-034 Enmienda 1: notice and auto-accepted rows", () => {
  it("shows the AI notice on Alertas", () => {
    renderWithProviders(<AlertsRegister projectId="p1" report={report()} />);
    expect(screen.getByTestId("ai-notice")).toHaveTextContent(
      "C2Pro usa IA y puede cometer errores: comprueba las citas antes de decidir.");
  });

  it("keeps an auto-accepted finding out of «Requieren tu decisión» but in «Todos», still decidable", async () => {
    const auto = { ...finding(1, "MEDIUM", "EPC-04"), decision: "CONFIRMED", acceptanceSource: "AUTO_C2PRO" as const };
    renderWithProviders(<SelectiveReview projectId="p1" report={report([FINDINGS[0], auto, FINDINGS[3]])} />);
    expect(screen.getByRole("tab", { name: "Requieren tu decisión (2)" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Todos (3)" }));
    const row = screen.getByTestId(`risk-row-${auto.id}`);
    expect(within(row).getByTestId(`risk-status-${auto.id}`)).toHaveTextContent("Aceptado por C2Pro");
    fireEvent.click(within(row).getByTestId(`risk-confirm-${auto.id}`));
    await waitFor(() => expect(decide).toHaveBeenCalledWith(auto, "CONFIRMED", ""));
  });
});
