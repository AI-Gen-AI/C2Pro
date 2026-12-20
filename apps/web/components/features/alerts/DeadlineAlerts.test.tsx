/** Test Suite ID: JV1-DEADLINE-ALERTS-UI */
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { DeadlineAlerts, type DeadlineAlert } from "./DeadlineAlerts";
import { DeadlineAlertsPreview } from "./DeadlineAlertsPreview";

const alert: DeadlineAlert = {
  id: "d-one",
  title: "Entrega del plan de obra",
  dueDate: "2026-10-25",
  severity: "high",
  status: { source: "schedule" },
  escalations: [
    { id: "event-2", date: "2026-10-24", from: "medium", to: "high" },
    { id: "event-1", date: "2026-10-20", from: "low", to: "medium" },
  ],
  evidence: {
    clause: "8.2",
    page: 14,
    quote: "El plan se entregará el 25 de octubre.",
  },
};

function setup(item: DeadlineAlert = alert, today = "2026-10-24") {
  const save = vi.fn().mockResolvedValue(undefined);
  render(
    <DeadlineAlerts alerts={[item]} today={today} onStatusChange={save} />,
  );
  return { save, user: userEvent.setup() };
}

describe("Alertas de plazo", () => {
  it.each([
    ["2026-10-23", "Quedan 2 días"],
    ["2026-10-24", "Queda 1 día"],
    ["2026-10-25", "Vence hoy"],
    ["2026-10-26", "Venció hace 1 día"],
    ["2026-10-27", "Venció hace 2 días"],
  ])("shows signed calendar days for %s", (today, expected) => {
    setup(alert, today);
    expect(screen.getByText("25 de octubre de 2026")).toHaveAttribute(
      "datetime",
      "2026-10-25",
    );
    expect(screen.getByText(expected)).toBeVisible();
    expect(screen.getByText("Gravedad alta")).toBeVisible();
  });

  it("presents all sources without promoting an unvalidated deadline", () => {
    const alerts: DeadlineAlert[] = [
      alert,
      { ...alert, id: "b", status: { source: "c2pro" } },
      { ...alert, id: "c", status: { source: "unvalidated" } },
      {
        ...alert,
        id: "d",
        status: { source: "user", value: "fulfilled", comment: "Entregado" },
      },
    ];
    render(
      <DeadlineAlerts
        alerts={alerts}
        today="2026-10-24"
        onStatusChange={vi.fn()}
      />,
    );
    for (const text of [
      "En riesgo según cronograma",
      "Validado por C2Pro",
      "Sin validar",
      "Cumplido",
      "Indicado por el usuario",
      "Entregado",
    ]) {
      expect(
        screen.getByText(text, { exact: true, selector: ":not(option)" }),
      ).toBeVisible();
    }
    expect(
      within(screen.getAllByRole("article")[3]).queryByText(/Venció/),
    ).not.toBeInTheDocument();
  });

  it("shows escalation history latest first, then links to the clause, page and exact quote", async () => {
    const { user } = setup();
    await user.click(screen.getByText("Historial de escalado"));
    const events = screen.getAllByRole("listitem");
    expect(events[0]).toHaveTextContent("De media a alta");
    expect(events[1]).toHaveTextContent("De baja a media");
    const link = screen.getByRole("link", { name: /Ver evidencia/ });
    expect(link.getAttribute("href")).toMatch(/^#/);
    const target = document.getElementById(link.getAttribute("href")!.slice(1));
    expect(target).toHaveTextContent("Cláusula 8.2 · Página 14");
    expect(target?.querySelector("blockquote")).toHaveTextContent(
      alert.evidence!.quote,
    );
  });

  it("does not invent history or an evidence link where none exists", async () => {
    const { user } = setup({ ...alert, escalations: [], evidence: undefined });
    await user.click(screen.getByText("Historial de escalado"));
    expect(
      screen.getByText("No hay cambios de gravedad registrados."),
    ).toBeVisible();
    expect(screen.getByText("Evidencia no disponible")).toBeVisible();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it.each([
    ["atRisk", "En riesgo"],
    ["fulfilled", "Cumplido"],
  ])(
    "requires a nonblank comment for %s, focuses the field and sends the trimmed entry",
    async (value, label) => {
      const { save, user } = setup();
      await user.click(screen.getByRole("button", { name: "Cambiar estado" }));
      await user.selectOptions(screen.getByLabelText("Nuevo estado"), value);
      const comment = screen.getByRole("textbox", {
        name: "Comentario obligatorio",
      });
      await user.type(comment, "   ");
      await user.click(screen.getByRole("button", { name: "Guardar estado" }));
      expect(screen.getByRole("alert")).toHaveTextContent(
        `Escribe un comentario para marcar el plazo como «${label}».`,
      );
      expect(comment).toHaveFocus();
      expect(save).not.toHaveBeenCalled();
      await user.type(comment, "Incidencia documentada  ");
      await user.click(screen.getByRole("button", { name: "Guardar estado" }));
      expect(save).toHaveBeenCalledExactlyOnceWith(alert.id, {
        value,
        comment: "Incidencia documentada",
      });
    },
  );

  it("does not require a comment for Sin validar and discards cancelled drafts", async () => {
    const { save, user } = setup();
    const edit = screen.getByRole("button", { name: "Cambiar estado" });
    await user.click(edit);
    await user.selectOptions(
      screen.getByLabelText("Nuevo estado"),
      "fulfilled",
    );
    await user.click(screen.getByRole("button", { name: "Cancelar" }));
    expect(save).not.toHaveBeenCalled();
    expect(edit).toHaveFocus();
    await user.click(edit);
    await user.selectOptions(
      screen.getByLabelText("Nuevo estado"),
      "unvalidated",
    );
    expect(
      screen.getByRole("textbox", { name: "Comentario (opcional)" }),
    ).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Guardar estado" }));
    expect(save).toHaveBeenCalledExactlyOnceWith(alert.id, {
      value: "unvalidated",
      comment: null,
    });
  });

  it("does not save twice while a change is pending or discard the draft when save fails", async () => {
    let reject!: (error: Error) => void;
    const save = vi.fn(
      () =>
        new Promise<void>((_, fail) => {
          reject = fail;
        }),
    );
    render(
      <DeadlineAlerts
        alerts={[alert]}
        today="2026-10-24"
        onStatusChange={save}
      />,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Cambiar estado" }));
    await user.selectOptions(screen.getByLabelText("Nuevo estado"), "atRisk");
    const comment = screen.getByRole("textbox", {
      name: "Comentario obligatorio",
    });
    await user.type(comment, "Falta una aprobación");
    await user.click(screen.getByRole("button", { name: "Guardar estado" }));
    const pending = screen.getByRole("button", { name: "Guardando…" });
    expect(pending).toBeDisabled();
    fireEvent.submit(pending.closest("form")!);
    expect(save).toHaveBeenCalledTimes(1);
    reject(new Error("offline"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No se pudo guardar el estado.",
    );
    expect(comment).toHaveValue("Falta una aprobación");
    expect(screen.getByText("En riesgo según cronograma")).toBeVisible();
  });

  it("updates only the edited mock, preserving its escalation history and marking the new source", async () => {
    render(<DeadlineAlertsPreview />);
    expect(screen.getByText(/Datos de ejemplo/)).toBeVisible();
    const user = userEvent.setup();
    const [first, second] = screen.getAllByRole("article");
    await user.click(
      within(first).getByRole("button", { name: "Cambiar estado" }),
    );
    await user.selectOptions(
      within(first).getByLabelText("Nuevo estado"),
      "fulfilled",
    );
    await user.type(
      within(first).getByRole("textbox", { name: "Comentario obligatorio" }),
      "Acta firmada",
    );
    await user.click(
      within(first).getByRole("button", { name: "Guardar estado" }),
    );
    expect(
      await within(first).findByText("Indicado por el usuario"),
    ).toBeVisible();
    expect(within(first).getByText("Acta firmada")).toBeVisible();
    expect(within(second).queryByText("Acta firmada")).not.toBeInTheDocument();
    await user.click(within(first).getByText("Historial de escalado"));
    expect(within(first).getAllByRole("listitem")).toHaveLength(2);
  });
});
