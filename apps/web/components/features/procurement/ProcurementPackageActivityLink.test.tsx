import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProcurementPackageActivityLink } from "./ProcurementPackageActivityLink";

const { list, approve } = vi.hoisted(() => ({
  list: vi.fn(),
  approve: vi.fn(),
}));

vi.mock(
  "@/lib/api/generated/structured-wbs-links/structured-wbs-links",
  () => ({
    listApprovedScheduleActivitiesApiV1ProjectsProjectIdStructuredWbsScheduleActivitiesGet:
      list,
    approveStructuredWbsLinkApiV1ProjectsProjectIdStructuredWbsCanonicalLinksPost:
      approve,
  }),
);

const WBS = {
  node_id: "22222222-2222-2222-2222-222222222222",
  code: "1.1",
  name: "Earthworks",
  baseline_id: "33333333-3333-3333-3333-333333333333",
  baseline_no: 1,
};

function activities(over: Record<string, unknown> = {}) {
  return {
    document_id: "44444444-4444-4444-4444-444444444444",
    revision_id: "55555555-5555-5555-5555-555555555555",
    blob_hash: "a".repeat(64),
    activities: [
      { activity: "A6", needed_on_site: "2027-03-16", row_locator: "Sheet!2" },
      { activity: "A9", needed_on_site: "2027-06-15", row_locator: "Sheet!3" },
    ],
    ...over,
  };
}

function mount(canEdit = true) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const refresh = vi.fn().mockResolvedValue(null);
  render(
    <QueryClientProvider client={client}>
      <ProcurementPackageActivityLink
        item={{ id: "pkg-1", wbs: WBS }}
        projectId="p-1"
        canEdit={canEdit}
        refresh={refresh}
      />
    </QueryClientProvider>,
  );
  return { refresh, user: userEvent.setup() };
}

beforeEach(() => {
  list.mockReset();
  approve.mockReset();
  list.mockResolvedValue(activities());
});

describe("Actividad del cronograma del paquete", () => {
  it("lista las actividades del cronograma aprobado con su fecha", async () => {
    mount();
    expect(await screen.findByText("A6 · 2027-03-16")).toBeVisible();
    expect(screen.getByText("A9 · 2027-06-15")).toBeVisible();
  });

  it("enlaza la actividad elegida con la identidad de la fuente aprobada", async () => {
    approve.mockResolvedValue({
      event_id: "66666666-6666-6666-6666-666666666666",
    });
    const { refresh, user } = mount();

    await user.selectOptions(
      await screen.findByRole("combobox", {
        name: /Actividad que fija la fecha en obra/,
      }),
      "Sheet!3",
    );
    await user.click(screen.getByRole("button", { name: "Enlazar actividad" }));

    await waitFor(() =>
      expect(approve).toHaveBeenCalledWith(
        "p-1",
        expect.objectContaining({
          family: "schedule",
          source_locator: "Sheet!3",
          expected_wbs_node_id: WBS.node_id,
          expected_wbs_baseline_id: WBS.baseline_id,
          approval: "APPROVE_CANONICAL_LINK",
        }),
      ),
    );
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("dice que no hay línea base aprobada en vez de enseñar un selector vacío", async () => {
    list.mockResolvedValue(activities({ document_id: null, activities: [] }));
    mount();
    expect(
      await screen.findByText(/no hay un cronograma aprobado como línea base/),
    ).toBeVisible();
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  it("no deja enlazar a un lector", async () => {
    mount(false);
    expect(
      screen.getByText("Solo lectura: tu rol no edita el plan."),
    ).toBeVisible();
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  it("avisa cuando el enlace no se puede aprobar", async () => {
    approve.mockRejectedValue(new Error("conflict"));
    const { user } = mount();

    await user.selectOptions(
      await screen.findByRole("combobox", {
        name: /Actividad que fija la fecha en obra/,
      }),
      "Sheet!2",
    );
    await user.click(screen.getByRole("button", { name: "Enlazar actividad" }));

    expect(await screen.findByText(/No se pudo enlazar/)).toBeVisible();
  });
});
