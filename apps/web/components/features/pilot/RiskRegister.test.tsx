import { cleanup, fireEvent, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders, screen, within } from "@/src/tests/test-utils";
import type { ReviewFindingResponse } from "@/lib/api/generated/models";
import { normalizeFinding, type PilotFinding } from "@/lib/pilot-review/findings";
import { RiskRegister } from "./RiskRegister";

function finding(ordinal: number, severity: string, control: string, extra: Record<string, unknown> = {}): PilotFinding {
  return normalizeFinding({
    ordinal,
    source_item_id: `i${ordinal}`,
    finding_id: `f${ordinal}`,
    risk: {
      title: `Título ${ordinal}`,
      description: `Explicación de la IA ${ordinal}. Consecuencia económica.`,
      severity_proposed: severity,
      severity_status: "PROPOSED_UNVALIDATED",
      finding_type: "RIESGO",
      epc_control_id: control,
      negotiation_ask: `Pedir ${ordinal}`,
      verification_citations: [
        { text: `texto literal ${ordinal}`, status: "VERIFIED_EXACT", claimed_page: 10 - ordinal, actual_page: 10 - ordinal, original_spans: [] },
      ],
      ...extra,
    },
    current: null,
    history: [],
  } as unknown as ReviewFindingResponse);
}

const FINDINGS = [
  finding(0, "MEDIUM", "EPC-04"),
  finding(1, "CRITICAL", "EPC-05"),
  finding(2, "HIGH", "EPC-02", { finding_type: "AUSENCIA" }),
  finding(3, "HIGH", "EPC-01"),
  finding(4, "LOW", "EPC-04"),
];

function rowTitles() {
  return screen.getAllByTestId(/^risk-row-/).map((row) => within(row).getByTestId(/^risk-title-/).textContent);
}

function view(props: Partial<React.ComponentProps<typeof RiskRegister>> = {}) {
  return renderWithProviders(
    <RiskRegister projectId="p1" findings={FINDINGS} documentId="doc-1" {...props} />,
  );
}

afterEach(cleanup);

describe("RiskRegister", () => {
  it("is a table with the register columns, severity first then control then ordinal", () => {
    view();
    const headers = screen.getAllByRole("columnheader").map((header) => header.textContent?.replace(/[▲▼]/g, "").trim());
    expect(headers).toEqual(["Gravedad", "Tipo", "Control EPC", "Riesgo", "Pág.", "Estado", "Acciones"]);
    expect(rowTitles()).toEqual(["Título 1", "Título 3", "Título 2", "Título 0", "Título 4"]);
    const first = screen.getAllByTestId(/^risk-row-/)[0];
    expect(first).toHaveTextContent("Crítica");
    expect(first).toHaveTextContent("Riesgo");
    expect(first).toHaveTextContent("EPC-05");
    expect(first).toHaveTextContent("Penalizaciones por demora");
    expect(first).toHaveTextContent("Requiere tu decisión");
  });

  it("filters by severity chips that show their counts", () => {
    view();
    expect(screen.getByTestId("risk-chip-ALTA")).toHaveTextContent("Alta (2)");
    expect(screen.getByTestId("risk-chip-CRITICA")).toHaveTextContent("Crítica (1)");
    fireEvent.click(screen.getByTestId("risk-chip-ALTA"));
    expect(rowTitles()).toEqual(["Título 3", "Título 2"]);
    fireEvent.click(screen.getByTestId("risk-chip-CRITICA"));
    expect(rowTitles()).toEqual(["Título 1", "Título 3", "Título 2"]);
    expect(screen.getByTestId("risk-register-count")).toHaveTextContent("Mostrando 3 de 5");
  });

  it("filters by type, control, status, decision toggle and free text, and clears the filters", () => {
    view();
    fireEvent.change(screen.getByLabelText("Tipo"), { target: { value: "AUSENCIA" } });
    expect(rowTitles()).toEqual(["Título 2"]);
    fireEvent.change(screen.getByLabelText("Tipo"), { target: { value: "all" } });
    fireEvent.change(screen.getByLabelText("Control EPC"), { target: { value: "EPC-04" } });
    expect(rowTitles()).toEqual(["Título 0", "Título 4"]);
    fireEvent.change(screen.getByLabelText("Control EPC"), { target: { value: "all" } });
    fireEvent.click(screen.getByLabelText("Solo lo que requiere decisión"));
    expect(rowTitles()).toEqual(["Título 1"]);
    fireEvent.click(screen.getByLabelText("Solo lo que requiere decisión"));
    fireEvent.change(screen.getByLabelText("Estado"), { target: { value: "PROPOSED" } });
    expect(rowTitles()).toHaveLength(4);
    fireEvent.change(screen.getByLabelText("Estado"), { target: { value: "all" } });
    fireEvent.change(screen.getByLabelText("Buscar"), { target: { value: "TÍTULO 3" } });
    expect(rowTitles()).toEqual(["Título 3"]);
    fireEvent.change(screen.getByLabelText("Buscar"), { target: { value: "zzz" } });
    expect(screen.getByTestId("risk-register-empty")).toHaveTextContent("Ningún hallazgo coincide con los filtros.");
    fireEvent.click(screen.getByRole("button", { name: "Limpiar filtros" }));
    expect(rowTitles()).toHaveLength(5);
  });

  it("sorts by a column and reverses it on the second click", () => {
    view();
    fireEvent.click(screen.getByTestId("risk-sort-page"));
    // page = 10 - ordinal: the highest ordinal has the lowest page
    expect(rowTitles()[0]).toBe("Título 4");
    expect(screen.getByRole("columnheader", { name: /Pág\./ })).toHaveAttribute("aria-sort", "ascending");
    fireEvent.click(screen.getByTestId("risk-sort-page"));
    expect(rowTitles()[0]).toBe("Título 0");
    fireEvent.click(screen.getByTestId("risk-sort-title"));
    expect(rowTitles()[0]).toBe("Título 0");
  });

  it("puts the findings that need a decision first when gatedFirst is set", () => {
    view({ gatedFirst: true, findings: [FINDINGS[3], FINDINGS[1], FINDINGS[0]] });
    expect(rowTitles()[0]).toBe("Título 1");
  });

  it("toggles what to ask, the literal quote and the AI explanation, each in its own panel", () => {
    view();
    const id = FINDINGS[1].id;
    expect(screen.queryByTestId(`risk-detail-${id}`)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Qué pedir: Título 1" }));
    expect(screen.getByTestId(`risk-ask-${id}`)).toHaveTextContent("Pedir 1");
    fireEvent.click(screen.getByRole("button", { name: "Qué pedir: Título 1" }));
    expect(screen.queryByTestId(`risk-ask-${id}`)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Cita: Título 1" }));
    const quotes = screen.getByTestId(`risk-quotes-${id}`);
    expect(quotes).toHaveTextContent("«texto literal 1»");
    expect(quotes).toHaveTextContent("pág. 9");
    expect(quotes).toHaveTextContent("Cita localizada en el documento");
    expect(quotes).not.toHaveTextContent("Explicación de la IA");
    expect(screen.queryByTestId(`risk-explain-${id}`)).toBeNull();

    fireEvent.click(screen.getByTestId(`risk-title-${id}`));
    const explain = screen.getByTestId(`risk-explain-${id}`);
    expect(explain).toHaveTextContent("Explicación de la IA 1. Consecuencia económica.");
    expect(explain).toHaveTextContent("no es una cita del contrato");
    expect(explain).not.toHaveTextContent("texto literal");
  });

  it("links to the PDF with ids only", () => {
    view();
    const link = screen.getByRole("link", { name: "Ver en el PDF: Título 1" });
    const href = link.getAttribute("href") ?? "";
    expect(href).toContain("/projects/p1/evidence?documentId=doc-1&page=9&finding=");
    expect(href).not.toContain("texto");
  });

  it("confirms a finding that does not need a decision (optional review of any row)", async () => {
    const onDecide = vi.fn().mockResolvedValue(undefined);
    view({ onDecide });
    fireEvent.click(screen.getByRole("button", { name: "Confirmar: Título 4" }));
    await waitFor(() => expect(onDecide).toHaveBeenCalledWith(expect.objectContaining({ title: "Título 4" }), "CONFIRMED", ""));
  });

  it("requires a reason for «No procede» and sends it", async () => {
    const onDecide = vi.fn().mockResolvedValue(undefined);
    view({ onDecide });
    fireEvent.click(screen.getByRole("button", { name: "No procede: Título 0" }));
    fireEvent.click(screen.getByTestId(`risk-dismiss-submit-${FINDINGS[0].id}`));
    expect(screen.getByTestId(`risk-error-${FINDINGS[0].id}`)).toHaveTextContent("Escribe el motivo");
    expect(onDecide).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Motivo (obligatorio) para «No procede»"), { target: { value: "Ya cubierto en el anexo" } });
    fireEvent.click(screen.getByTestId(`risk-dismiss-submit-${FINDINGS[0].id}`));
    await waitFor(() =>
      expect(onDecide).toHaveBeenCalledWith(expect.objectContaining({ title: "Título 0" }), "DISMISSED", "Ya cubierto en el anexo"));
  });

  it("shows a Spanish error and keeps the row when the decision fails", async () => {
    const onDecide = vi.fn().mockRejectedValue(new Error("500"));
    view({ onDecide });
    fireEvent.click(screen.getByRole("button", { name: "Confirmar: Título 4" }));
    expect(await screen.findByTestId(`risk-error-${FINDINGS[4].id}`)).toHaveTextContent("No se pudo registrar la decisión");
  });

  it("offers no decision buttons without onDecide and none on a decided row", () => {
    view();
    expect(screen.queryByRole("button", { name: /^Confirmar:/ })).toBeNull();
    cleanup();
    const decided = { ...FINDINGS[0], decision: "CONFIRMED" as const };
    view({ findings: [decided], onDecide: vi.fn() });
    expect(screen.getByTestId(`risk-status-${decided.id}`)).toHaveTextContent("Confirmado");
    expect(screen.queryByRole("button", { name: /^Confirmar:/ })).toBeNull();
  });

  it("lets a facet own the control filter", () => {
    const onControlFilterChange = vi.fn();
    view({ controlFilter: "EPC-04", onControlFilterChange });
    expect(rowTitles()).toEqual(["Título 0", "Título 4"]);
    fireEvent.change(screen.getByLabelText("Control EPC"), { target: { value: "EPC-01" } });
    expect(onControlFilterChange).toHaveBeenCalledWith("EPC-01");
  });

  it("the top variant is a plain table without filters", () => {
    view({ variant: "top" });
    expect(screen.queryByTestId("risk-register-filters")).toBeNull();
    expect(screen.queryByTestId("risk-sort-page")).toBeNull();
    expect(screen.getAllByTestId(/^risk-row-/)).toHaveLength(5);
  });

  it("labels an auto-accepted row «Aceptado por C2Pro», filters by it and still offers both decisions", async () => {
    const auto = { ...finding(5, "MEDIUM", "EPC-06"), decision: "CONFIRMED", acceptanceSource: "AUTO_C2PRO" as const };
    const human = { ...finding(6, "MEDIUM", "EPC-07"), decision: "CONFIRMED", acceptanceSource: "HUMAN" as const };
    const onDecide = vi.fn().mockResolvedValue(undefined);
    view({ findings: [...FINDINGS, auto, human], onDecide });
    expect(screen.getByTestId(`risk-status-${auto.id}`)).toHaveTextContent("Aceptado por C2Pro");
    expect(screen.getByTestId(`risk-auto-hint-${auto.id}`)).toHaveTextContent("Sin revisión humana");
    expect(screen.getByTestId(`risk-row-${auto.id}`)).toHaveAttribute("data-status", "AUTO_ACCEPTED");
    expect(screen.getByTestId(`risk-status-${human.id}`)).toHaveTextContent("Confirmado");
    // A person-confirmed row is final; the auto-accepted one keeps Confirmar / No procede.
    expect(screen.queryByTestId(`risk-confirm-${human.id}`)).toBeNull();
    fireEvent.change(screen.getByLabelText("Estado"), { target: { value: "AUTO_ACCEPTED" } });
    expect(rowTitles()).toEqual(["Título 5"]);
    fireEvent.click(screen.getByTestId(`risk-confirm-${auto.id}`));
    await waitFor(() => expect(onDecide).toHaveBeenCalledWith(auto, "CONFIRMED", ""));
    fireEvent.click(screen.getByTestId(`risk-dismiss-${auto.id}`));
    fireEvent.click(screen.getByTestId(`risk-dismiss-submit-${auto.id}`));
    expect(await screen.findByTestId(`risk-error-${auto.id}`)).toHaveTextContent("Escribe el motivo");
    expect(onDecide).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByLabelText(/Motivo/), { target: { value: "Cláusula no aplica" } });
    fireEvent.click(screen.getByTestId(`risk-dismiss-submit-${auto.id}`));
    await waitFor(() => expect(onDecide).toHaveBeenCalledWith(auto, "DISMISSED", "Cláusula no aplica"));
  });
});
