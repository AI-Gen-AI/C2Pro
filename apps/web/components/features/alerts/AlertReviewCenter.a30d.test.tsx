/**
 * JV1-A30d: operational alerts table — readable labels, design-system actions,
 * no internal identifiers, and one severity source with the Review.
 */
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@/src/tests/test-utils";
import { AlertReviewCenter, type ReviewAlert } from "@/components/features/alerts/AlertReviewCenter";

const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;

const persistedAlerts: ReviewAlert[] = [
  {
    id: "f5368a4f-1111-4111-8111-111111111111",
    title: "Coherence Score withheld: missing dimensions schedule, budget",
    severity: "medium",
    status: "pending",
    backendStatus: "open",
    ruleCode: "AUDIT_INCOMPLETE",
    clauseId: "__AUDIT_INCOMPLETE__",
  },
  {
    id: "0b7c2d10-2222-4222-8222-222222222222",
    title: "Penalización por retraso sin tope",
    // Stored placeholder of an unassessed N4 finding: must not be shown as "Baja".
    severity: "low",
    severityStatus: "UNASSESSED",
    status: "pending",
    backendStatus: "open",
    clauseId: "33333333-3333-4333-8333-333333333333",
    clauseLabel: "12.3",
    addressableClauseId: "33333333-3333-4333-8333-333333333333",
    sourceDocumentId: "44444444-4444-4444-8444-444444444444",
    findingReview: {
      documentId: "44444444-4444-4444-8444-444444444444",
      quote: "El Contratista abonará el 0,5 % por día de retraso",
      pageNumber: 7,
    },
  },
];

function renderPersisted(alerts: ReviewAlert[] = persistedAlerts) {
  const onApprove = vi.fn().mockResolvedValue(undefined);
  const onReject = vi.fn().mockResolvedValue(undefined);
  const onResolve = vi.fn().mockResolvedValue(undefined);
  render(
    <AlertReviewCenter
      projectId="proj-a30d"
      alerts={alerts}
      onApprove={onApprove}
      onReject={onReject}
      onResolve={onResolve}
    />,
  );
  return { onApprove, onReject, onResolve };
}

describe("JV1-A30d alerts table", () => {
  it("renders a design-system table with Spanish headers and readable labels", () => {
    renderPersisted();
    const table = screen.getByRole("table", { name: /alertas del proyecto/i });
    for (const header of ["Alerta", "Severidad", "Estado", "Cláusula", "Evidencia", "Acciones"]) {
      expect(within(table).getByRole("columnheader", { name: header })).toBeInTheDocument();
    }
    expect(screen.getAllByText("Pendiente")).toHaveLength(2);
    expect(screen.getByText("Auditoría incompleta")).toBeInTheDocument();
    expect(screen.queryByText(/pending|__AUDIT_INCOMPLETE__/)).not.toBeInTheDocument();
  });

  it("shows no UUID or internal sentinel anywhere in the table text", () => {
    renderPersisted();
    const table = screen.getByRole("table", { name: /alertas del proyecto/i });
    expect(table.textContent ?? "").not.toMatch(UUID);
    expect(table.textContent ?? "").not.toContain("__AUDIT_INCOMPLETE__");
    // Action buttons are named by the alert title, never by its id.
    for (const button of within(table).getAllByRole("button")) {
      expect(button.textContent ?? "").not.toMatch(UUID);
      expect(button.getAttribute("aria-label") ?? "").not.toMatch(UUID);
    }
    // The verified clause shows its human reference.
    expect(within(table).getByRole("link", { name: /ver evidencia en el documento: 12\.3/i })).toHaveTextContent("12.3");
  });

  it("wires Aprobar / Rechazar / Resolver buttons to the existing handlers", async () => {
    const { onApprove, onReject, onResolve } = renderPersisted();
    const title = "Penalización por retraso sin tope";
    const id = "0b7c2d10-2222-4222-8222-222222222222";

    fireEvent.click(screen.getByRole("button", { name: `Aprobar: ${title}` }));
    fireEvent.click(screen.getByRole("checkbox", { name: /confirmo la aprobación/i }));
    fireEvent.click(screen.getByRole("button", { name: /confirmar aprobación/i }));
    await waitFor(() => expect(onApprove).toHaveBeenCalledWith(id));

    fireEvent.click(screen.getByRole("button", { name: `Rechazar: ${title}` }));
    fireEvent.change(screen.getByLabelText(/motivo del rechazo/i), { target: { value: "Falso positivo" } });
    fireEvent.click(screen.getByRole("button", { name: /confirmar rechazo/i }));
    await waitFor(() => expect(onReject).toHaveBeenCalledWith(id, "Falso positivo"));

    fireEvent.click(screen.getByRole("button", { name: `Resolver: ${title}` }));
    fireEvent.change(screen.getByLabelText(/notas de resolución/i), { target: { value: "Cláusula corregida" } });
    fireEvent.click(screen.getByRole("button", { name: /confirmar resolución/i }));
    await waitFor(() => expect(onResolve).toHaveBeenCalledWith(id, "Cláusula corregida", undefined));

    for (const label of ["Aprobar", "Rechazar", "Resolver"]) {
      expect(screen.getAllByRole("button", { name: new RegExp(`^${label}:`) })).toHaveLength(2);
    }
  });

  it.each([
    ["open", "Pendiente"],
    ["acknowledged", "Aprobada"],
    ["resolved", "Resuelta"],
    ["dismissed", "Rechazada"],
    ["investigating", "Estado desconocido"],
    ["pending__AUDIT_INCOMPLETE__", "Estado desconocido"],
  ])("maps backend status %s to %s, never the raw enum", (backendStatus, label) => {
    renderPersisted([
      { id: "a-s", title: "Estado", severity: "high", status: "pending", backendStatus },
    ]);
    const badge = screen.getByTestId("alert-status-a-s");
    expect(badge).toHaveTextContent(label);
    expect(badge.textContent).not.toContain(backendStatus);
  });

  it("shows the Review severity source: unassessed, AI-proposed or assessed — never the placeholder", () => {
    renderPersisted([
      { id: "a-un", title: "Sin severidad", severity: "low", severityStatus: "UNASSESSED", status: "pending" },
      {
        id: "a-pr",
        title: "Propuesta",
        severity: "low",
        severityStatus: "PROPOSED_UNVALIDATED",
        severityProposed: "high",
        status: "pending",
      },
      { id: "a-as", title: "Regla", severity: "critical", status: "pending" },
    ]);
    expect(screen.getByTestId("alert-severity-a-un")).toHaveTextContent("Sin evaluar");
    expect(screen.getByTestId("alert-severity-a-un")).not.toHaveTextContent(/baja|low/i);
    expect(screen.getByTestId("alert-severity-a-pr")).toHaveTextContent("Propuesta (IA): Alta");
    expect(screen.getByTestId("alert-severity-a-as")).toHaveTextContent("Crítica");

    // Unassessed sorts after assessed and proposed severities.
    const rows = screen.getAllByRole("row").slice(1).map((row) => row.textContent ?? "");
    expect(rows[0]).toContain("Regla");
    expect(rows[1]).toContain("Propuesta");
    expect(rows[2]).toContain("Sin severidad");
  });

  it("links a finding-derived alert to its review item with quote and page", () => {
    renderPersisted();
    const link = screen.getByRole("link", { name: "Ver en Revisión: Penalización por retraso sin tope" });
    expect(link).toHaveAttribute(
      "href",
      "/projects/proj-a30d/review?itemId=44444444-4444-4444-8444-444444444444",
    );
    expect(screen.getByTestId("alert-finding-quote-0b7c2d10-2222-4222-8222-222222222222")).toHaveTextContent(
      "El Contratista abonará el 0,5 % por día de retraso",
    );
    expect(screen.getByTestId("alert-finding-page-0b7c2d10-2222-4222-8222-222222222222")).toHaveTextContent(
      "Página 7",
    );
  });

  it("links to the review queue without inventing quote, page or item when they are unknown", () => {
    renderPersisted([
      { id: "a-f", title: "Hallazgo sin cita", severity: "low", severityStatus: "UNASSESSED", status: "pending", findingReview: {} },
    ]);
    expect(screen.getByRole("link", { name: "Ver en Revisión: Hallazgo sin cita" })).toHaveAttribute(
      "href",
      "/projects/proj-a30d/review",
    );
    expect(screen.queryByTestId("alert-finding-quote-a-f")).not.toBeInTheDocument();
    expect(screen.queryByTestId("alert-finding-page-a-f")).not.toBeInTheDocument();
  });

  it("does not offer a review link for rule alerts", () => {
    renderPersisted([persistedAlerts[0]]);
    expect(screen.queryByRole("link", { name: /ver en revisión/i })).not.toBeInTheDocument();
  });
});
