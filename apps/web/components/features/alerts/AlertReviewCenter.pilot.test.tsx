/**
 * JV1-F1: provisional alerts proposed by the AI — badge, Confirmar / No procede (reason required),
 * filters by severity, control and type, and the explanatory empty state.
 */
import { cleanup } from "@testing-library/react";
import { englishFindings } from "@/src/tests/english-sweep";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@/src/tests/test-utils";
import { AlertReviewCenter, type ReviewAlert } from "@/components/features/alerts/AlertReviewCenter";

afterEach(cleanup);

const quote = { text: "Penalización sin tope.", page: 14, pageConfirmed: true, clause: "12.3", status: "VERIFIED_EXACT" as const, spans: [] };

function alert(id: string, over: Partial<ReviewAlert> = {}): ReviewAlert {
  return {
    id,
    title: `Alerta ${id}`,
    severity: "high",
    status: "pending",
    backendStatus: "open",
    severityStatus: "PROPOSED_UNVALIDATED",
    severityProposed: "high",
    aiProposed: true,
    controlId: "EPC-05",
    findingType: "RIESGO",
    negotiationAsk: "Pedir un tope del 10%",
    quotes: [quote],
    quoteDocumentId: "doc-1",
    ...over,
  };
}

function renderCenter(alerts: ReviewAlert[], handlers: Partial<{ onReject: (id: string, reason: string) => Promise<void> }> = {}) {
  return render(
    <AlertReviewCenter
      projectId="p1"
      alerts={alerts}
      onApprove={vi.fn().mockResolvedValue(undefined)}
      onReject={handlers.onReject ?? vi.fn().mockResolvedValue(undefined)}
      onResolve={vi.fn().mockResolvedValue(undefined)}
    />,
  );
}

describe("AlertReviewCenter — provisional AI alerts", () => {
  it("shows the AI badge, control, type, ask and the quote with page and a link to the PDF", () => {
    renderCenter([alert("a1")]);
    expect(screen.getByTestId("alert-ai-badge-a1")).toHaveTextContent("Propuesta por IA");
    expect(screen.getByTestId("alert-control-a1")).toHaveTextContent("Penalizaciones por demora (EPC-05)");
    expect(screen.getByTestId("alert-ask-a1")).toHaveTextContent("Qué pedir: Pedir un tope del 10%");
    const q = screen.getByTestId("alert-quote-a1-0");
    expect(q).toHaveTextContent("pág. 14");
    expect(q).toHaveTextContent("Cita localizada en el documento");
    const href = within(q).getByRole("link", { name: "Ver en el documento" }).getAttribute("href") ?? "";
    expect(href).toBe("/projects/p1/evidence?documentId=doc-1&page=14&finding=a1&q=0");
    expect(href).not.toContain("quote=");
  });

  it("an ordinary alert keeps Aprobar / Rechazar and has no AI badge", () => {
    renderCenter([alert("a2", { aiProposed: false, controlId: null, findingType: null, quotes: undefined, negotiationAsk: undefined })]);
    expect(screen.queryByTestId("alert-ai-badge-a2")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Aprobar:/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Rechazar:/ })).toBeInTheDocument();
  });

  it("'No procede' requires a reason before it can be sent", async () => {
    const onReject = vi.fn().mockResolvedValue(undefined);
    renderCenter([alert("a1")], { onReject });
    fireEvent.click(screen.getByRole("button", { name: /^No procede:/ }));
    const dialog = screen.getByRole("dialog", { name: "No procede" });
    const submit = within(dialog).getByRole("button", { name: "Registrar «No procede»" });
    expect(submit).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Por qué no procede (obligatorio)"), { target: { value: "   " } });
    expect(submit).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Por qué no procede (obligatorio)"), { target: { value: "El tope ya está en el anexo 3" } });
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    await waitFor(() => expect(onReject).toHaveBeenCalledWith("a1", "El tope ya está en el anexo 3"));
  });

  it("'Confirmar' asks for an explicit confirmation", () => {
    renderCenter([alert("a1")]);
    fireEvent.click(screen.getByRole("button", { name: /^Confirmar:/ }));
    const dialog = screen.getByRole("dialog", { name: "Confirmar hallazgo" });
    expect(within(dialog).getByRole("button", { name: "Confirmar hallazgo" })).toBeDisabled();
    fireEvent.click(within(dialog).getByLabelText("He revisado la evidencia disponible y confirmo este hallazgo."));
    expect(within(dialog).getByRole("button", { name: "Confirmar hallazgo" })).toBeEnabled();
  });

  it("filters by severity, control and type", () => {
    renderCenter([
      alert("a1", { severity: "critical", severityProposed: "critical", controlId: "EPC-05", findingType: "RIESGO" }),
      alert("a2", { severity: "low", severityProposed: "low", controlId: "EPC-07", findingType: "AUSENCIA" }),
      alert("a3", { severity: "low", severityProposed: "low", controlId: "EPC-05", findingType: "INCOHERENCIA" }),
    ]);
    expect(screen.getAllByTestId(/^alert-row-/)).toHaveLength(3);

    fireEvent.change(screen.getByLabelText("Filtrar por gravedad"), { target: { value: "low" } });
    expect(screen.getAllByTestId(/^alert-row-/)).toHaveLength(2);

    fireEvent.change(screen.getByLabelText("Filtrar por control"), { target: { value: "EPC-05" } });
    expect(screen.getAllByTestId(/^alert-row-/)).toHaveLength(1);
    expect(screen.getByTestId("alert-row-a3")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Filtrar por gravedad"), { target: { value: "all" } });
    fireEvent.change(screen.getByLabelText("Filtrar por control"), { target: { value: "all" } });
    fireEvent.change(screen.getByLabelText("Filtrar por tipo"), { target: { value: "AUSENCIA" } });
    expect(screen.getAllByTestId(/^alert-row-/)).toHaveLength(1);
    expect(screen.getByTestId("alert-row-a2")).toBeInTheDocument();
  });

  it("explains an empty list", () => {
    renderCenter([]);
    expect(screen.getByTestId("alerts-empty")).toHaveTextContent(
      "No hay resultados disponibles todavía.",
    );
  });

  it("keeps the plain filter message when alerts exist but none match", () => {
    renderCenter([alert("a1")]);
    fireEvent.change(screen.getByLabelText("Filtrar por tipo"), { target: { value: "AUSENCIA" } });
    expect(screen.queryByTestId("alerts-empty")).not.toBeInTheDocument();
    expect(screen.getByText("No hay alertas para este filtro.")).toBeInTheDocument();
  });

  it("shows no English text or raw codes with alerts, filters and the empty state", () => {
    const withAlerts = renderCenter([alert("a1"), alert("a2", { aiProposed: false, controlId: null, findingType: null, quotes: undefined, negotiationAsk: undefined })]);
    expect(englishFindings(withAlerts.container)).toEqual([]);
    cleanup();
    const empty = renderCenter([]);
    expect(englishFindings(empty.container)).toEqual([]);
  });
});
