/** Test Suite ID: JV1-DEADLINE-ALERTS-API */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectDeadlines } from "./ProjectDeadlines";
import type { ContractDeadlineResponse } from "@/lib/alerts/deadlines-api";

const { api } = vi.hoisted(() => ({ api: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ orvalApiClient: api }));
const listing = "/api/v1/projects/project-1/deadlines";
const evidence = {
  revision_id: "rev-a",
  document_id: "doc-a",
  clause_id: "clause-a",
  quote: "Submit drawings by October 25.",
  page: 8,
  page_end: 9,
};
function deadline(
  overrides: Partial<ContractDeadlineResponse> = {},
): ContractDeadlineResponse {
  return {
    id: "deadline-1",
    alert_id: "alert-1",
    title: "Entrega de planos",
    due_date: "2026-10-25",
    as_of: "2026-10-23",
    days_remaining: 2,
    severity: "high",
    status: "unconfirmed",
    proposal: "validated_by_c2pro",
    evidence,
    unresolved_reason: null,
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
      await screen.findByRole("article", { name: "Entrega de planos" }),
    ).toBeVisible();
  });

  it("suppresses expired proposals and preserves confirmed completion and user provenance", async () => {
    api.mockResolvedValue({
      items: [
        deadline({ days_remaining: -1 }),
        deadline({
          id: "next",
          title: "Prueba de carga",
          days_remaining: -2,
          status: "on_track",
        }),
        deadline({
          id: "done",
          title: "Acta firmada",
          days_remaining: -3,
          status: "completed",
          severity: null,
        }),
        deadline({ id: "today", title: "Control de hoy", days_remaining: 0 }),
        deadline({
          id: "at-risk",
          title: "En riesgo previo",
          status: "at_risk",
          proposal: "validated_by_c2pro",
        }),
      ],
    });
    start();
    expect(await screen.findAllByText("Vencido sin confirmar")).toHaveLength(2);
    const done = screen.getByRole("article", { name: "Acta firmada" });
    expect(within(done).getByText("Cumplido")).toBeVisible();
    expect(within(done).getByText("Indicado por el usuario")).toBeVisible();
    expect(within(done).queryByText(/^Gravedad/)).not.toBeInTheDocument();
    const atRisk = screen.getByRole("article", { name: "En riesgo previo" });
    expect(
      within(atRisk).getByText("En riesgo", { exact: true }),
    ).toBeVisible();
    const today = screen.getByRole("article", { name: "Control de hoy" });
    expect(within(today).getByText("Vence hoy")).toBeVisible();
    expect(within(today).getByText("Sin validar")).toBeVisible();
  });

  it("separates unresolved relative deadlines and pins evidence to revision, clause and page", async () => {
    api.mockResolvedValue({
      items: [
        deadline(),
        deadline({
          id: "relative",
          alert_id: "alert-2",
          title: "Plan de seguridad",
          due_date: null,
          days_remaining: null,
          severity: null,
          unresolved_reason: "relative_to_event",
          evidence: { ...evidence, quote: "30 días desde el acta." },
        }),
      ],
    });
    start();
    const unresolved = await screen.findByRole("region", {
      name: "Plazos sin fecha fija",
    });
    expect(within(unresolved).getByText(/30 días desde el acta/)).toBeVisible();
    expect(
      within(unresolved).queryByText(/Gravedad|Quedan|Venció hace/),
    ).not.toBeInTheDocument();
    expect(
      within(unresolved).getByRole("link", { name: "Ver evidencia" }),
    ).toHaveAttribute(
      "href",
      "/projects/project-1/evidence?documentId=doc-a&revisionId=rev-a&highlightId=clause-a&deadline=relative",
    );
    expect(within(unresolved).getByText(/Páginas 8/)).toBeVisible();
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
      name: "Entrega de planos",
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
    ["fulfilled", "completed"],
    ["atRisk", "at_risk"],
  ])(
    "sends no PATCH until %s has a trimmed comment, then applies the server result",
    async (option, status) => {
      api
        .mockResolvedValueOnce({ items: [deadline()] })
        .mockResolvedValueOnce(
          deadline({ status: "completed", severity: null }),
        );
      const { user } = start();
      const card = await screen.findByRole("article", {
        name: "Entrega de planos",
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
        await within(card).findByText("Cumplido", { selector: ":not(option)" }),
      ).toBeVisible();
      expect(patchCalls()).toEqual([
        expect.objectContaining({
          url: `${listing}/deadline-1/status`,
          data: { status, comment: "Acta firmada" },
        }),
      ]);
    },
  );

  it("updates optimistically and rolls back only the failing row, keeping the draft on API conflict", async () => {
    let fail!: (value: unknown) => void;
    api
      .mockResolvedValueOnce({
        items: [
          deadline(),
          deadline({ id: "d2", title: "Segundo plazo", status: "at_risk" }),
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
      name: "Entrega de planos",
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
      await within(card).findByText("Cumplido", { selector: ":not(option)" }),
    ).toBeVisible();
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
      within(screen.getByRole("article", { name: "Segundo plazo" })).getByText(
        "En riesgo",
      ),
    ).toBeVisible();
  });

  it("keeps a successful sibling edit when a concurrent optimistic edit rolls back", async () => {
    let fail!: (error: Error) => void;
    api.mockResolvedValueOnce({
      items: [deadline(), deadline({ id: "d2", title: "Otro trámite" })],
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
        title: "Otro trámite",
        status: "on_track",
        severity: "medium",
      }),
    );
    const { user } = start();
    const first = await screen.findByRole("article", {
      name: "Entrega de planos",
    });
    const second = screen.getByRole("article", { name: "Otro trámite" });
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
    expect(
      await within(first).findByText("En riesgo", { selector: ":not(option)" }),
    ).toBeVisible();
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
      within(second).getByText("En plazo", { selector: ":not(option)" }),
    ).toBeVisible();
    expect(within(second).getByText("Gravedad media")).toBeVisible();
  });

  it("orders the milestone list by contractual date and filters by the visible status", async () => {
    api.mockResolvedValue({
      items: [
        deadline({
          id: "later",
          title: "Último",
          due_date: "2026-12-25",
          days_remaining: 63,
        }),
        deadline({
          id: "earlier",
          title: "Primero",
          due_date: "2026-10-22",
          days_remaining: -1,
        }),
        deadline({
          id: "middle",
          title: "Segundo",
          due_date: "2026-11-25",
          days_remaining: 33,
          status: "at_risk",
        }),
      ],
    });
    const { user } = start("milestones");
    await screen.findByRole("article", { name: "Primero" });
    expect(
      screen
        .getAllByRole("article")
        .map((article) => article.getAttribute("aria-labelledby"))
        .map((id) => document.getElementById(id!)!.textContent),
    ).toEqual(["Primero", "Segundo", "Último"]);
    const filter = screen.getByLabelText("Filtrar por estado");
    await user.selectOptions(filter, "overdue");
    expect(screen.getAllByRole("article")).toHaveLength(1);
    expect(screen.getByRole("article", { name: "Primero" })).toBeVisible();
    await user.selectOptions(filter, "fulfilled");
    expect(screen.getByText("No hay plazos con este estado.")).toBeVisible();
  });
});
