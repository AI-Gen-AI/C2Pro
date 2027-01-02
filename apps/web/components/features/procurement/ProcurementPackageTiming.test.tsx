import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProcurementPackageTiming } from "./ProcurementPackageTiming";

const { read, list, save, confirm } = vi.hoisted(() => ({
  read: vi.fn(),
  list: vi.fn(),
  save: vi.fn(),
  confirm: vi.fn(),
}));

vi.mock("@/lib/api/generated/procurement-plan/procurement-plan", () => ({
  readPackageTimingApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdTimingGet:
    read,
  listNeedActivitiesApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdNeedActivitiesGet:
    list,
  savePackageTimingApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdTimingPut:
    save,
  confirmPackageTimingApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdTimingConfirmPost:
    confirm,
}));

const LINK = "11111111-1111-1111-1111-111111111111";

function timing(over: Record<string, unknown> = {}) {
  return {
    version: 0,
    required_on_site: null,
    activity_key: null,
    activity_locator: null,
    link_event_id: null,
    order_evidence_origin: null,
    order_evidence_ref: null,
    steps: [],
    confirmed: false,
    confirmation_current: false,
    confirmed_at: null,
    confirmed_by: null,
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
      <ProcurementPackageTiming
        projectId="p-1"
        packageId="pkg-1"
        cacheScope="scope"
        canEdit={canEdit}
        refresh={refresh}
      />
    </QueryClientProvider>,
  );
  return { refresh, user: userEvent.setup() };
}

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(
    screen.getByRole("button", {
      name: /Plazo del paquete: fechas, etapas y confirmación/,
    }),
  );
}

async function answerOrder(user: ReturnType<typeof userEvent.setup>) {
  for (const label of [
    "Depende de Fabricación",
    "Depende de Transporte",
    "Depende de Inspección o FAT",
    "Depende de Aduana",
  ]) {
    await user.selectOptions(screen.getByLabelText(label), "adjudicacion");
  }
}

async function fillReferences(user: ReturnType<typeof userEvent.setup>) {
  for (const label of [
    "Referencia de Fabricación",
    "Referencia de Transporte",
    "Referencia de Inspección o FAT",
    "Referencia de Aduana",
  ]) {
    await user.type(screen.getByLabelText(label), "No aplica");
  }
}

beforeEach(() => {
  read.mockReset();
  list.mockReset();
  save.mockReset();
  confirm.mockReset();
  list.mockResolvedValue({
    activities: [
      {
        link_event_id: LINK,
        activity_name: "Montaje de estructura",
        activity: "ACT-1",
        row_locator: "Plan!12",
      },
    ],
    list_may_be_incomplete: false,
  });
});

describe("Plazo del paquete", () => {
  it("enseña el estado guardado y no deja escribir a un lector", async () => {
    read.mockResolvedValue(timing());
    const { user } = mount(false);

    await open(user);

    expect(await screen.findByText(/Sin fecha confirmada/)).toBeVisible();
    expect(
      screen.getByText("Solo lectura: tu rol no edita el plan."),
    ).toBeVisible();
    expect(screen.queryByLabelText("Actividad aprobada que fija la fecha")).toBeNull();
  });

  it("guarda las etapas con la actividad elegida y la versión leída", async () => {
    read.mockResolvedValue(timing());
    save.mockResolvedValue(timing({ version: 1 }));
    const { refresh, user } = mount();

    await open(user);
    await screen.findByText(/Sin fecha confirmada/);
    await user.selectOptions(
      screen.getByLabelText("Actividad aprobada que fija la fecha"),
      LINK,
    );
    await fillReferences(user);
    await answerOrder(user);
    await user.click(screen.getByRole("button", { name: "Guardar el plazo" }));

    await waitFor(() => expect(save).toHaveBeenCalled());
    const [project, pkg, body] = save.mock.calls[0];
    expect(project).toBe("p-1");
    expect(pkg).toBe("pkg-1");
    expect(body.expected_version).toBe(0);
    expect(body.link_event_id).toBe(LINK);
    expect(body.steps.map((step: { stage: string }) => step.stage)).toEqual([
      "fabrication",
      "transport",
      "inspection_or_fat",
      "customs",
    ]);
    expect(body.steps[0].evidence_ref).toBe("No aplica");
    expect(body.steps[0].predecessors).toEqual([]);
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("no deja guardar sin actividad aprobada", async () => {
    read.mockResolvedValue(timing());
    const { user } = mount();

    await open(user);
    await screen.findByText(/Sin fecha confirmada/);
    await fillReferences(user);

    expect(screen.getByRole("button", { name: "Guardar el plazo" })).toBeDisabled();
    expect(save).not.toHaveBeenCalled();
  });

  it("explica el conflicto de versión en vez de sobrescribir", async () => {
    read.mockResolvedValue(timing());
    save.mockRejectedValue({ response: { status: 409 } });
    const { user } = mount();

    await open(user);
    await screen.findByText(/Sin fecha confirmada/);
    await user.selectOptions(
      screen.getByLabelText("Actividad aprobada que fija la fecha"),
      LINK,
    );
    await fillReferences(user);
    await answerOrder(user);
    await user.click(screen.getByRole("button", { name: "Guardar el plazo" }));

    expect(
      await screen.findByText(/Otra persona cambió el plazo mientras editabas/),
    ).toBeVisible();
  });

  it("confirma la versión guardada y avisa de que ya cuenta", async () => {
    read.mockResolvedValue(
      timing({
        version: 1,
        required_on_site: "2027-03-15",
        link_event_id: LINK,
        steps: [
          {
            stage: "fabrication",
            calendar_days: 45,
            evidence_origin: "approved_source",
            evidence_ref: "contrato.pdf:3",
            predecessors: [],
          },
        ],
      }),
    );
    confirm.mockResolvedValue(timing({ version: 2, confirmed: true }));
    const { refresh, user } = mount();

    await open(user);
    expect(await screen.findByText(/Fecha necesaria en obra/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Confirmar el plazo" }));

    await waitFor(() =>
      expect(confirm).toHaveBeenCalledWith("p-1", "pkg-1", { expected_version: 1 }),
    );
    expect(await screen.findByText(/Plazo confirmado/)).toBeVisible();
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });


  it("dice que la confirmación sigue vigente cuando el cronograma aprobado la respalda", async () => {
    read.mockResolvedValue(
      timing({
        version: 2,
        required_on_site: "2027-03-15",
        link_event_id: LINK,
        confirmed: true,
        confirmation_current: true,
        confirmed_at: "2027-01-02T10:00:00Z",
        confirmed_by: LINK,
      }),
    );
    const { user } = mount();

    await open(user);

    expect(await screen.findByText(/Confirmado el/)).toBeVisible();
    expect(screen.queryByText(/ya no es válida/)).toBeNull();
    expect(screen.getByText(/Fecha necesaria en obra: 15 mar 2027\./)).toBeVisible();
    expect(screen.getByRole("button", { name: "Confirmar el plazo" })).toBeDisabled();
  });

  it("avisa de que la confirmación ya no vale y no presenta la fecha como vigente", async () => {
    read.mockResolvedValue(
      timing({
        version: 2,
        required_on_site: "2027-03-15",
        link_event_id: LINK,
        confirmed: true,
        confirmation_current: false,
        confirmed_at: "2027-01-02T10:00:00Z",
        confirmed_by: LINK,
      }),
    );
    const { user } = mount();

    await open(user);

    expect(await screen.findByText(/La confirmación ya no es válida/)).toBeVisible();
    expect(
      screen.getByText(/Fecha necesaria en obra: 15 mar 2027 \(sin respaldo del cronograma aprobado\)\./),
    ).toBeVisible();
    expect(screen.queryByText(/Confirmado el/)).toBeNull();
    // Se puede volver a confirmar en cuanto se elija la actividad: el botón no queda muerto.
    expect(screen.getByRole("button", { name: "Confirmar el plazo" })).not.toBeDisabled();
  });

  it("no deja guardar mientras no se haya respondido de qué depende cada etapa", async () => {
    read.mockResolvedValue(timing());
    const { user } = mount();

    await open(user);
    await screen.findByText(/Sin fecha confirmada/);
    await user.selectOptions(
      screen.getByLabelText("Actividad aprobada que fija la fecha"),
      LINK,
    );
    await fillReferences(user);

    expect(
      await screen.findByText(/Dinos de qué depende cada etapa/),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "Guardar el plazo" })).toBeDisabled();
    expect(save).not.toHaveBeenCalled();
  });

  it("un orden sin responder sigue sin responder al abrir y guardar", async () => {
    read.mockResolvedValue(
      timing({
        version: 1,
        required_on_site: "2027-03-15",
        link_event_id: LINK,
        steps: [
          {
            stage: "fabrication",
            calendar_days: 45,
            evidence_origin: "user_confirmed",
            evidence_ref: "contrato.pdf:3",
            predecessors: null,
          },
        ],
      }),
    );
    const { user } = mount();

    await open(user);
    expect(await screen.findByLabelText("Depende de Fabricación")).toHaveValue(
      "sin-responder",
    );
  });

  it("no confirma mientras haya cambios sin guardar", async () => {
    read.mockResolvedValue(
      timing({
        version: 1,
        required_on_site: "2027-03-15",
        link_event_id: LINK,
        steps: [
          {
            stage: "fabrication",
            calendar_days: 45,
            evidence_origin: "user_confirmed",
            evidence_ref: "contrato.pdf:3",
            predecessors: [],
          },
        ],
      }),
    );
    const { user } = mount();

    await open(user);
    const confirmButton = await screen.findByRole("button", {
      name: "Confirmar el plazo",
    });
    expect(confirmButton).toBeEnabled();

    await user.clear(screen.getByLabelText("Días de Fabricación"));
    await user.type(screen.getByLabelText("Días de Fabricación"), "50");

    expect(
      screen.getByRole("button", { name: "Confirmar el plazo" }),
    ).toBeDisabled();
    expect(confirm).not.toHaveBeenCalled();
  });

});
