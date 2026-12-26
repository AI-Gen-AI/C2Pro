/** Test Suite ID: JV1-DEADLINE-ALERTS-API */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectDeadlines } from "./ProjectDeadlines";
import type { ContractDeadlineResponse } from "@/lib/alerts/deadlines-api";

const { api } = vi.hoisted(() => {
  // Reload generated alert consumers if another suite brought in the real
  // client before this fixture installs its mock.
  vi.resetModules();
  return { api: vi.fn() };
});
vi.mock("@/lib/api/client", () => ({ orvalApiClient: api }));
const listing = "/api/v1/projects/project-1/deadlines";
const evidence = {
  revision_id: "rev-a",
  document_id: "doc-a",
  clause_id: "clause-a",
  clause: "3.1",
  quote: "3.1 The Works shall achieve Practical Completion by 25 October 2026.",
  page: 8,
  page_end: 9,
};
const numberedEvidence = (code: string) => ({
  ...evidence,
  clause: code,
  quote: `${code} The deadline is 25 October 2026.`,
});
function deadline(
  overrides: Partial<ContractDeadlineResponse> = {},
): ContractDeadlineResponse {
  return {
    id: "deadline-1",
    alert_id: "alert-1",
    title:
      "3.1 The Works shall commence and shall achieve Practical Completion",
    due_date: "2026-10-25",
    as_of: "2026-10-23",
    days_remaining: 2,
    severity: "high",
    status: "unconfirmed",
    proposal: "validated_by_c2pro",
    evidence,
    unresolved_reason: null,
    display_status: "validated_by_c2pro",
    forecast_status: null,
    ...overrides,
  };
}
function start(mode: "alerts" | "milestones" = "alerts") {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  render(
    <QueryClientProvider client={qc}>
      <ProjectDeadlines projectId="project-1" mode={mode} />
    </QueryClientProvider>,
  );
  return { user: userEvent.setup(), qc };
}
const patchCalls = () =>
  api.mock.calls
    .map(([config]) => config)
    .filter(({ method }) => method === "PATCH");

beforeEach(() => api.mockReset());

describe("Deadline API integration", () => {
  it("shows loading followed by empty, using the project GET", async () => {
    let resolve!: (value: { items: [] }) => void;
    api.mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    start();
    expect(screen.getByRole("status")).toHaveTextContent("Cargando los plazos");
    expect(api).toHaveBeenCalledWith(
      expect.objectContaining({
        url: listing,
        method: "GET",
        signal: expect.any(AbortSignal),
      }),
    );
    resolve({ items: [] });
    expect(
      await screen.findByText(
        "No hay plazos contractuales para este proyecto.",
      ),
    ).toBeVisible();
  });

  it("shows a recoverable error rather than zero deadlines or mock data", async () => {
    api
      .mockRejectedValueOnce(new Error("service offline"))
      .mockResolvedValueOnce({ items: [deadline()] });
    const { user } = start();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No se pudieron cargar los plazos.",
    );
    expect(screen.queryByText(/datos de ejemplo/i)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(
      await screen.findByRole("article", {
        name: "Fin de obra · Cláusula 3.1",
      }),
    ).toBeVisible();
  });

  it("suppresses expired proposals and preserves confirmed completion and user provenance", async () => {
    api.mockResolvedValue({
      items: [
        deadline({
          days_remaining: -1,
          display_status: "vencido_sin_confirmar",
        }),
        deadline({
          id: "next",
          evidence: numberedEvidence("4.1"),
          days_remaining: -2,
          status: "on_track",
          display_status: "vencido_sin_confirmar",
          forecast_status: "on_track",
          severity: "critical",
        }),
        deadline({
          id: "done",
          evidence: numberedEvidence("4.2"),
          days_remaining: -3,
          status: "completed",
          display_status: "completed",
          severity: "critical",
        }),
        deadline({
          id: "done-no-severity",
          evidence: numberedEvidence("4.3"),
          days_remaining: -3,
          status: "completed",
          display_status: "completed",
          severity: null,
        }),
        deadline({
          id: "today",
          evidence: numberedEvidence("4.4"),
          days_remaining: 0,
          severity: "critical",
        }),
        deadline({
          id: "schedule",
          evidence: numberedEvidence("4.5"),
          display_status: "at_risk_by_schedule",
        }),
        deadline({
          id: "unvalidated",
          evidence: numberedEvidence("4.6"),
          display_status: "unvalidated",
        }),
        deadline({
          id: "overdue-risk",
          evidence: numberedEvidence("4.7"),
          days_remaining: -3,
          severity: "critical",
          status: "at_risk",
          display_status: "vencido_sin_confirmar",
          forecast_status: "at_risk",
        }),
        deadline({
          id: "at-risk",
          evidence: numberedEvidence("4.8"),
          status: "at_risk",
          display_status: "at_risk",
          forecast_status: "at_risk",
          proposal: "validated_by_c2pro",
        }),
      ],
    });
    start();
    expect(await screen.findAllByText("Vencido sin confirmar")).toHaveLength(3);
    const overdue = within(
      screen.getByRole("article", { name: "Plazo contractual · Cláusula 4.1" }),
    );
    expect(overdue.getByText("Vencido sin confirmar")).toBeVisible();
    expect(overdue.getByText("Gravedad crítica")).toBeVisible();
    expect(overdue.getByText("Previsión").nextElementSibling).toHaveTextContent(
      "En plazo",
    );
    const otherOverdue = within(
      screen.getByRole("article", { name: "Plazo contractual · Cláusula 4.7" }),
    );
    expect(
      otherOverdue.getByText("Previsión").nextElementSibling,
    ).toHaveTextContent("En riesgo");
    const scheduled = within(
      screen.getByRole("article", { name: "Plazo contractual · Cláusula 4.5" }),
    );
    expect(scheduled.getByText("En riesgo según cronograma")).toBeVisible();
    expect(scheduled.queryByText("Previsión")).not.toBeInTheDocument();
    expect(
      within(
        screen.getByRole("article", {
          name: "Plazo contractual · Cláusula 4.6",
        }),
      ).getByText("Sin validar"),
    ).toBeVisible();
    const done = screen.getByRole("article", {
      name: "Plazo contractual · Cláusula 4.2",
    });
    expect(within(done).getByText("Cumplido")).toBeVisible();
    expect(within(done).getByText("Indicado por el usuario")).toBeVisible();
    expect(within(done).getByText("Gravedad crítica")).toBeVisible();
    const doneWithoutSeverity = within(
      screen.getByRole("article", { name: "Plazo contractual · Cláusula 4.3" }),
    );
    expect(doneWithoutSeverity.getByText("Cumplido")).toBeVisible();
    expect(
      doneWithoutSeverity.queryByText(/^Gravedad/),
    ).not.toBeInTheDocument();
    const atRisk = screen.getByRole("article", {
      name: "Plazo contractual · Cláusula 4.8",
    });
    expect(
      within(atRisk).getByText("Estado del plazo").nextElementSibling,
    ).toHaveTextContent("En riesgo");
    expect(
      within(atRisk).getByText("Previsión").nextElementSibling,
    ).toHaveTextContent("En riesgo");
    const today = screen.getByRole("article", {
      name: "Plazo contractual · Cláusula 4.4",
    });
    expect(within(today).getByText("Vence hoy")).toBeVisible();
    expect(within(today).getByText("Validado por C2Pro")).toBeVisible();
    expect(within(today).getByText("Gravedad crítica")).toBeVisible();
  });

  it.each(["milestones", "alerts"] as const)(
    "keeps the card heading, page, quote and link on the same clause in %s",
    async (mode) => {
      const relativeQuote =
        "3.2 The Contractor shall achieve the structural milestone within 120 days of commencement, as stated in clause 3.1.";
      const relativeEvidence = {
        ...evidence,
        clause_id: "clause-b",
        clause: "3.2",
        quote: relativeQuote,
        page: 10,
        page_end: 10,
      };
      api.mockResolvedValue({
        items: [
          deadline(),
          deadline({
            id: "relative",
            alert_id: "alert-2",
            due_date: null,
            days_remaining: null,
            severity: null,
            unresolved_reason: "relative_to_event",
            display_status: "unvalidated",
            evidence: relativeEvidence,
          }),
        ],
      });
      start(mode);
      const fixed = within(
        await screen.findByRole("article", {
          name: "Fin de obra · Cláusula 3.1",
        }),
      );
      expect(fixed.getByText("Cláusula 3.1 · Páginas 8 a 9")).toBeVisible();
      expect(fixed.getByRole("blockquote")).toHaveTextContent(
        `«${evidence.quote}»`,
      );
      expect(
        fixed.getByRole("link", { name: "Ver evidencia" }),
      ).toHaveAttribute(
        "href",
        "/projects/project-1/evidence?documentId=doc-a&revisionId=rev-a&highlightId=clause-a&deadline=deadline-1",
      );
      const unresolved = within(
        screen.getByRole("region", {
          name: "Plazos sin fecha fija",
        }),
      );
      const relative = within(
        unresolved.getByRole("article", {
          name: "Hito estructural · Cláusula 3.2",
        }),
      );
      expect(relative.getByText("Cláusula 3.2 · Página 10")).toBeVisible();
      expect(relative.getByRole("blockquote")).toHaveTextContent(
        `«${relativeQuote}»`,
      );
      expect(
        relative.queryByText(/Gravedad|Quedan|Venció hace/),
      ).not.toBeInTheDocument();
      expect(
        relative.getByRole("link", { name: "Ver evidencia" }),
      ).toHaveAttribute(
        "href",
        "/projects/project-1/evidence?documentId=doc-a&revisionId=rev-a&highlightId=clause-b&deadline=relative",
      );
      expect(screen.queryByText(deadline().title)).not.toBeInTheDocument();
    },
  );

  it("does not borrow a clause number from the heading or a reference in an unnumbered quote", async () => {
    api.mockResolvedValue({
      items: [
        deadline({
          evidence: {
            ...evidence,
            clause: null,
            quote: "3.2 días desde el inicio, según la cláusula 3.3.",
          },
        }),
      ],
    });
    start();
    const card = within(
      await screen.findByRole("article", { name: "Plazo contractual" }),
    );
    expect(
      card.getByText("Cláusula contractual · Páginas 8 a 9"),
    ).toBeVisible();
  });

  it("does not treat a decimal followed by a capitalized word as a verified clause", async () => {
    const quote = "3.2 Días hasta el inicio de la obra.";
    api.mockResolvedValue({
      items: [deadline({ evidence: { ...evidence, clause: null, quote } })],
    });
    start();
    const card = within(
      await screen.findByRole("article", { name: "Inicio de obra" }),
    );
    expect(
      card.getByText("Cláusula contractual · Páginas 8 a 9"),
    ).toBeVisible();
    expect(card.getByRole("blockquote")).toHaveTextContent(quote);
    expect(
      screen.queryByRole("article", { name: /Cláusula 3\.2/ }),
    ).not.toBeInTheDocument();
  });

  it("uses the verified clause even when the citation starts with a different number", async () => {
    const quote = "3.1 The Contractor shall achieve the structural milestone.";
    api.mockResolvedValue({
      items: [deadline({ evidence: { ...evidence, clause: "3.2", quote } })],
    });
    start();
    const card = within(
      await screen.findByRole("article", {
        name: "Hito estructural · Cláusula 3.2",
      }),
    );
    expect(card.getByText("Cláusula 3.2 · Páginas 8 a 9")).toBeVisible();
    expect(card.getByRole("blockquote")).toHaveTextContent(quote);
    expect(
      screen.queryByRole("article", { name: /Cláusula 3\.1/ }),
    ).not.toBeInTheDocument();
  });

  it("loads only the requested canonical history and shows real severity transitions", async () => {
    api.mockResolvedValueOnce({ items: [deadline()] }).mockResolvedValueOnce({
      alert_id: "alert-1",
      items: [
        {
          event_type: "severity",
          from: null,
          to: "medium",
          as_of: "2026-10-19",
        },
        {
          event_type: "status",
          from: "unconfirmed",
          to: "at_risk",
          as_of: "2026-10-20",
        },
        {
          event_type: "severity",
          from: "medium",
          to: "high",
          as_of: "2026-10-23",
        },
      ],
    });
    const { user } = start();
    const card = await screen.findByRole("article", {
      name: "Fin de obra · Cláusula 3.1",
    });
    expect(api).toHaveBeenCalledTimes(1);
    await user.click(within(card).getByText("Historial de escalado"));
    const items = await within(card).findAllByRole("listitem");
    expect(items[0]).toHaveTextContent("De media a alta");
    expect(items[1]).toHaveTextContent(/gravedad.*media/i);
    expect(items).toHaveLength(2);
    expect(api).toHaveBeenLastCalledWith(
      expect.objectContaining({
        url: "/api/v1/alerts/alert-1/history",
        method: "GET",
      }),
    );
  });

  it.each([
    ["fulfilled", "completed", "Cumplido"],
    ["atRisk", "at_risk", "En riesgo"],
  ] as const)(
    "sends no PATCH until %s has a trimmed comment, then applies the server result",
    async (option, status, label) => {
      api.mockResolvedValueOnce({ items: [deadline()] }).mockResolvedValueOnce(
        deadline({
          status,
          display_status: status,
          forecast_status: status === "at_risk" ? "at_risk" : null,
        }),
      );
      const { user } = start();
      const card = await screen.findByRole("article", {
        name: "Fin de obra · Cláusula 3.1",
      });
      await user.click(
        within(card).getByRole("button", { name: "Cambiar estado" }),
      );
      await user.selectOptions(
        within(card).getByLabelText("Nuevo estado"),
        option,
      );
      await user.type(
        within(card).getByRole("textbox", { name: "Comentario obligatorio" }),
        "   ",
      );
      await user.click(
        within(card).getByRole("button", { name: "Guardar estado" }),
      );
      expect(within(card).getByRole("alert")).toHaveTextContent(
        "Escribe un comentario",
      );
      expect(patchCalls()).toHaveLength(0);
      await user.type(
        within(card).getByRole("textbox", { name: "Comentario obligatorio" }),
        "  Acta firmada  ",
      );
      await user.click(
        within(card).getByRole("button", { name: "Guardar estado" }),
      );
      expect(
        await within(card).findByText("Indicado por el usuario"),
      ).toBeVisible();
      expect(
        within(card).getByText("Estado del plazo").nextElementSibling,
      ).toHaveTextContent(label);
      expect(patchCalls()).toEqual([
        expect.objectContaining({
          url: `${listing}/deadline-1/status`,
          data: { status, comment: "Acta firmada" },
        }),
      ]);
    },
  );

  it("keeps the last confirmed state and preserves the draft on API conflict", async () => {
    let fail!: (value: unknown) => void;
    api
      .mockResolvedValueOnce({
        items: [
          deadline(),
          deadline({
            id: "d2",
            evidence: numberedEvidence("4.9"),
            status: "at_risk",
            display_status: "at_risk",
            forecast_status: "at_risk",
          }),
        ],
      })
      .mockImplementationOnce(
        () =>
          new Promise((_, reject) => {
            fail = reject;
          }),
      );
    const { user } = start();
    const card = await screen.findByRole("article", {
      name: "Fin de obra · Cláusula 3.1",
    });
    await user.click(
      within(card).getByRole("button", { name: "Cambiar estado" }),
    );
    await user.selectOptions(
      within(card).getByLabelText("Nuevo estado"),
      "fulfilled",
    );
    await user.type(
      within(card).getByRole("textbox", { name: "Comentario obligatorio" }),
      "Acta firmada",
    );
    await user.click(
      within(card).getByRole("button", { name: "Guardar estado" }),
    );
    expect(
      within(card).queryByText("Cumplido", { selector: ":not(option)" }),
    ).not.toBeInTheDocument();
    expect(within(card).getByText("Validado por C2Pro")).toBeVisible();
    expect(
      within(card).getByRole("button", { name: "Guardando…" }),
    ).toBeDisabled();
    await act(async () => {
      fail({ response: { status: 409 } });
    });
    expect(await within(card).findByText("Validado por C2Pro")).toBeVisible();
    expect(
      within(card).getByRole("textbox", { name: "Comentario obligatorio" }),
    ).toHaveValue("Acta firmada");
    expect(within(card).getByRole("alert")).toHaveTextContent(
      "Los datos han cambiado",
    );
    expect(
      within(
        screen.getByRole("article", {
          name: "Plazo contractual · Cláusula 4.9",
        }),
      ).getByText("Estado del plazo").nextElementSibling,
    ).toHaveTextContent("En riesgo");
  });

  it("keeps a successful sibling edit when a concurrent save fails", async () => {
    let fail!: (error: Error) => void;
    api.mockResolvedValueOnce({
      items: [
        deadline(),
        deadline({ id: "d2", evidence: numberedEvidence("4.9") }),
      ],
    });
    api.mockImplementationOnce(
      () =>
        new Promise((_, reject) => {
          fail = reject;
        }),
    );
    api.mockResolvedValueOnce(
      deadline({
        id: "d2",
        evidence: numberedEvidence("4.9"),
        status: "on_track",
        display_status: "on_track",
        forecast_status: "on_track",
        severity: "medium",
      }),
    );
    const { user } = start();
    const first = await screen.findByRole("article", {
      name: "Fin de obra · Cláusula 3.1",
    });
    const second = screen.getByRole("article", {
      name: "Plazo contractual · Cláusula 4.9",
    });
    await user.click(
      within(first).getByRole("button", { name: "Cambiar estado" }),
    );
    await user.selectOptions(
      within(first).getByLabelText("Nuevo estado"),
      "atRisk",
    );
    await user.type(
      within(first).getByRole("textbox", { name: "Comentario obligatorio" }),
      "Falta firma",
    );
    await user.click(
      within(first).getByRole("button", { name: "Guardar estado" }),
    );
    expect(within(first).getByText("Validado por C2Pro")).toBeVisible();
    await user.click(
      within(second).getByRole("button", { name: "Cambiar estado" }),
    );
    await user.selectOptions(
      within(second).getByLabelText("Nuevo estado"),
      "onTrack",
    );
    await user.click(
      within(second).getByRole("button", { name: "Guardar estado" }),
    );
    expect(await within(second).findByText("Gravedad media")).toBeVisible();
    await act(async () => {
      fail(new Error("offline"));
    });
    expect(await within(first).findByText("Validado por C2Pro")).toBeVisible();
    expect(
      within(second).getByText("Estado del plazo").nextElementSibling,
    ).toHaveTextContent("En plazo");
    expect(within(second).getByText("Gravedad media")).toBeVisible();
  });

  it("resets a manual forecast to Sin confirmar and restores the API's proposal", async () => {
    api
      .mockResolvedValueOnce({
        items: [
          deadline({
            status: "on_track",
            display_status: "on_track",
            forecast_status: "on_track",
          }),
        ],
      })
      .mockResolvedValueOnce(
        deadline({
          display_status: "at_risk_by_schedule",
          proposal: "at_risk_by_schedule",
        }),
      );
    const { user } = start();
    const card = within(
      await screen.findByRole("article", {
        name: "Fin de obra · Cláusula 3.1",
      }),
    );
    expect(card.getByText("Previsión")).toBeVisible();
    await user.click(card.getByRole("button", { name: "Cambiar estado" }));
    await user.selectOptions(
      card.getByLabelText("Nuevo estado"),
      card.getByRole("option", { name: /^Sin confirmar/ }),
    );
    await user.click(card.getByRole("button", { name: "Guardar estado" }));
    expect(await card.findByText("En riesgo según cronograma")).toBeVisible();
    expect(card.queryByText("Previsión")).not.toBeInTheDocument();
    expect(patchCalls()).toEqual([
      expect.objectContaining({
        data: { status: "unconfirmed", comment: null },
      }),
    ]);
  });

  it("does not guess a display state from the previous backend contract", async () => {
    api.mockResolvedValueOnce({
      items: [
        deadline({ display_status: undefined, forecast_status: undefined }),
      ],
    });
    start();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No se pudieron cargar los plazos.",
    );
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
  });

  it("orders the milestone list by contractual date and filters by the visible status", async () => {
    api.mockResolvedValue({
      items: [
        deadline({
          id: "later",
          evidence: numberedEvidence("5.1"),
          due_date: "2026-12-25",
          days_remaining: 63,
        }),
        deadline({
          id: "earlier",
          evidence: numberedEvidence("5.2"),
          due_date: "2026-10-22",
          days_remaining: -1,
          display_status: "vencido_sin_confirmar",
        }),
        deadline({
          id: "middle",
          evidence: numberedEvidence("5.3"),
          due_date: "2026-11-25",
          days_remaining: 33,
          status: "at_risk",
          display_status: "at_risk",
          forecast_status: "at_risk",
        }),
      ],
    });
    const { user } = start("milestones");
    await screen.findByRole("article", {
      name: "Plazo contractual · Cláusula 5.2",
    });
    expect(
      screen
        .getAllByRole("article")
        .map((article) => article.getAttribute("aria-labelledby"))
        .map((id) => document.getElementById(id!)!.textContent),
    ).toEqual([
      "Plazo contractual · Cláusula 5.2",
      "Plazo contractual · Cláusula 5.3",
      "Plazo contractual · Cláusula 5.1",
    ]);
    const filter = screen.getByLabelText("Filtrar por estado");
    await user.selectOptions(filter, "overdue");
    expect(screen.getAllByRole("article")).toHaveLength(1);
    expect(
      screen.getByRole("article", { name: "Plazo contractual · Cláusula 5.2" }),
    ).toBeVisible();
    await user.selectOptions(filter, "fulfilled");
    expect(screen.getByText("No hay plazos con este estado.")).toBeVisible();
  });
});
