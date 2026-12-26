import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProcurementNeedDate } from "./ProcurementNeedDate";
import { ProjectProcurementPlan } from "./ProjectProcurementPlan";

const mock = vi.hoisted(() => ({
  load: vi.fn(),
  needActivities: vi.fn(),
  needPreview: vi.fn(),
  save: vi.fn(),
  wbs: vi.fn(),
  auth: { isLoaded: true, userId: "actor-1", orgId: "org-1" },
  profile: {
    data: { user: { role: "admin", is_active: true } },
    isError: false,
  },
}));
vi.mock("@clerk/nextjs", () => ({ useAuth: () => mock.auth }));
vi.mock("@/hooks/useWBSTree", () => ({ useWBSTree: () => mock.wbs() }));
vi.mock("@/lib/api/generated/authentication/authentication", () => ({
  useGetMeApiV1AuthMeGet: () => mock.profile,
}));
vi.mock("@/lib/api/generated/procurement-plan/procurement-plan", () => ({
  readProcurementPlanApiV1ProjectsProjectIdProcurementPlanGet: mock.load,
  listNeedActivitiesApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdNeedActivitiesGet:
    mock.needActivities,
  previewNeedDateApiV1ProjectsProjectIdProcurementPlanPackagesPackageIdNeedDatePreviewGet:
    mock.needPreview,
  createProcurementPackageApiV1ProjectsProjectIdProcurementPlanPackagesPost:
    mock.save,
}));
const approved = { approved: true, baseline_id: "wbs-1" };
const nodes = [
  {
    id: "parent",
    code: "1",
    name: "Estructura",
    children: [
      { id: "approved-node", code: "1.2", name: "Montaje", children: [] },
    ],
  },
];
const project = { project_id: "project-1", as_of: "2026-12-23" };
const saved = {
  id: "pkg-1",
  reference: "BUY-10",
  name: "Paquete de montaje",
  wbs: {
    node_id: "approved-node",
    code: "1.2",
    name: "Montaje",
    baseline_id: "wbs-1",
    baseline_no: 2,
  },
  incoterm: { code: "FCA", place: "Cartagena" },
  components: [
    {
      id: "part-1",
      reference: "1A",
      name: "Montaje de soportes",
      strategy: "subcontract_installation_only",
    },
  ],
  wbs_history: [],
  current_status: null,
  status_history: [],
};

beforeEach(() => {
  mock.load.mockReset().mockResolvedValue({ ...project, packages: [] });
  mock.save.mockReset().mockResolvedValue(saved);
  mock.wbs.mockReset().mockReturnValue({ authority: approved, items: nodes });
  mock.profile.data.user.role = "admin";
});

function start() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ProjectProcurementPlan projectId="project-1" />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

async function fill(user: ReturnType<typeof userEvent.setup>) {
  await user.click(
    await screen.findByRole("button", { name: "Nuevo paquete" }),
  );
  const form = within(screen.getByRole("form"));
  await user.type(form.getByLabelText("Referencia"), "BUY-10");
  await user.type(
    form.getByLabelText("Nombre del paquete"),
    "Paquete de montaje",
  );
  await user.selectOptions(
    form.getByLabelText("Nodo WBS aprobado"),
    "approved-node",
  );
  return form;
}

describe("Plan de compras", () => {
  it("loads only the real plan and retries without showing a fake empty state", async () => {
    mock.load
      .mockReset()
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValueOnce({ ...project, packages: [] });
    const user = start();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No se pudo cargar",
    );
    expect(screen.queryByText(/No hay paquetes/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(await screen.findByText(/No hay paquetes/)).toBeVisible();
    expect(mock.load).toHaveBeenCalledWith(
      "project-1",
      expect.any(AbortSignal),
    );
  });

  it("renders approved WBS, sourced components and Incoterm but no editor for a viewer", async () => {
    mock.profile.data.user.role = "viewer";
    mock.load.mockResolvedValue({
      ...project,
      packages: [
        saved,
        {
          ...saved,
          id: "2",
          reference: "BUY-11",
          incoterm: null,
          components: [],
        },
      ],
    });
    start();
    const card = within(await screen.findByRole("article", { name: /BUY-10/ }));
    expect(card.getByText("1.2 · Montaje")).toBeVisible();
    expect(card.getByText("Línea base 2")).toBeVisible();
    expect(card.getByText("FCA · Cartagena")).toBeVisible();
    expect(card.getByText("Subcontrata solo montaje")).toBeVisible();
    expect(screen.getByText("Sin informar")).toBeVisible();
    expect(screen.getByText("Sin componentes registrados.")).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "Nuevo paquete" }),
    ).not.toBeInTheDocument();
  });

  it("does not offer creation from a WBS draft", async () => {
    mock.wbs.mockReturnValue({ authority: { approved: false }, items: nodes });
    start();
    expect(
      await screen.findByRole("link", { name: "Abrir WBS" }),
    ).toHaveAttribute("href", "/projects/project-1/wbs");
    expect(
      screen.queryByRole("button", { name: "Nuevo paquete" }),
    ).not.toBeInTheDocument();
  });

  it("requires an explicit component strategy and saves only the chosen approved node", async () => {
    mock.load
      .mockResolvedValueOnce({ ...project, packages: [] })
      .mockResolvedValue({ ...project, packages: [saved] });
    const user = start();
    const form = await fill(user);
    await user.selectOptions(form.getByLabelText("Incoterm 2020"), "FCA");
    await user.type(form.getByLabelText("Lugar pactado"), "Cartagena");
    await user.click(form.getByRole("button", { name: "Añadir componente" }));
    const part = within(form.getByRole("group", { name: "Componente 1" }));
    await user.type(part.getByLabelText("Referencia"), "1A");
    await user.type(part.getByLabelText("Nombre"), "Montaje de soportes");
    expect(part.getByLabelText("Estrategia")).toHaveValue("");
    await user.click(form.getByRole("button", { name: "Guardar paquete" }));
    expect(mock.save).not.toHaveBeenCalled();
    await user.selectOptions(
      part.getByLabelText("Estrategia"),
      "subcontract_installation_only",
    );
    await user.click(form.getByRole("button", { name: "Guardar paquete" }));
    expect(await screen.findByText("Paquete registrado.")).toBeVisible();
    expect(mock.save).toHaveBeenCalledWith("project-1", {
      reference: "BUY-10",
      name: "Paquete de montaje",
      wbs_node_id: "approved-node",
      incoterm: { code: "FCA", place: "Cartagena" },
      components: [
        {
          reference: "1A",
          name: "Montaje de soportes",
          strategy: "subcontract_installation_only",
        },
      ],
    });
    expect(
      await screen.findByRole("article", { name: /BUY-10/ }),
    ).toBeVisible();
  });

  it("preserves entries when saving fails and lets the user cancel or remove unneeded components", async () => {
    mock.save.mockRejectedValue(new Error("stale node"));
    const user = start();
    const form = await fill(user);
    await user.click(form.getByRole("button", { name: "Añadir componente" }));
    await user.click(form.getByRole("button", { name: "Quitar componente 1" }));
    expect(
      form.queryByRole("group", { name: "Componente 1" }),
    ).not.toBeInTheDocument();
    await user.click(form.getByRole("button", { name: "Guardar paquete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No se pudo guardar",
    );
    expect(form.getByLabelText("Referencia")).toHaveValue("BUY-10");
    await user.click(form.getByRole("button", { name: "Cancelar" }));
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
  });
});

describe("Fecha necesaria en obra", () => {
  beforeEach(() => {
    mock.needActivities.mockReset();
    mock.needPreview.mockReset();
    mock.needActivities.mockResolvedValue({
      activities: [
        {
          link_event_id: "opaque-event-a",
          activity_name: "Montar soportes",
          activity: "ACT-100",
          row_locator: "Plan!2",
        },
        {
          link_event_id: "opaque-event-b",
          activity_name: "Instalar tubería",
          activity: "ACT-200",
          row_locator: "Plan!3",
        },
      ],
      list_may_be_incomplete: false,
    });
  });

  function mountNeedDate() {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ProcurementNeedDate
          projectId="one"
          packageId="package"
          cacheScope="org/user"
        />
      </QueryClientProvider>,
    );
    return userEvent.setup();
  }

  it("uses only the chosen activity and shows its approved date and row without a calendar-day shift", async () => {
    mock.needPreview.mockResolvedValue({
      needed_on_site: "2026-11-01",
      activity: "ACT-200",
      row_locator: "Plan!3",
    });
    const user = mountNeedDate();
    expect(mock.needActivities).not.toHaveBeenCalled();
    await user.click(
      screen.getByRole("button", { name: "Consultar fecha necesaria en obra" }),
    );
    const picker = await screen.findByRole("combobox", {
      name: "Actividad enlazada",
    });
    const submit = screen.getByRole("button", { name: "Comprobar fecha" });
    expect(picker).toHaveValue("");
    expect(submit).toBeDisabled();
    expect(
      screen.getByRole("option", { name: "Instalar tubería (Plan!3)" }),
    ).toBeVisible();
    await user.selectOptions(picker, "opaque-event-b");
    expect(screen.getByText("Fila de origen: Plan!3 · ACT-200.")).toBeVisible();
    expect(mock.needPreview).not.toHaveBeenCalled();
    await user.click(submit);
    expect(
      await screen.findByText(/Cronograma aprobado: ACT-200 · Plan!3/),
    ).toBeVisible();
    expect(screen.getByText(/1 nov 2026/)).toHaveAttribute(
      "datetime",
      "2026-11-01",
    );
    expect(mock.needPreview).toHaveBeenCalledWith(
      "one",
      "package",
      { link_event_id: "opaque-event-b" },
      expect.any(AbortSignal),
    );
    await user.selectOptions(picker, "opaque-event-a");
    expect(
      screen.queryByText(/Cronograma aprobado: ACT-200/),
    ).not.toBeInTheDocument();
    expect(mock.needPreview).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "Ocultar consulta" }));
    await user.click(
      screen.getByRole("button", { name: "Consultar fecha necesaria en obra" }),
    );
    expect(await screen.findByRole("combobox")).toHaveValue("");
  });

  it("leaves the date unavailable for an unverified source without substituting another activity", async () => {
    mock.needPreview.mockResolvedValue({
      needed_on_site: null,
      missing_reason: "need_milestone_link_not_current_or_not_authorized",
    });
    const user = mountNeedDate();
    await user.click(
      screen.getByRole("button", { name: "Consultar fecha necesaria en obra" }),
    );
    await user.selectOptions(
      await screen.findByRole("combobox"),
      "opaque-event-a",
    );
    await user.click(screen.getByRole("button", { name: "Comprobar fecha" }));
    expect(await screen.findByText(/Fecha no disponible/)).toBeVisible();
    expect(document.querySelector("time")).not.toBeInTheDocument();
  });

  it("can retry a failed activity list and reports an empty result without guessing", async () => {
    mock.needActivities
      .mockReset()
      .mockRejectedValueOnce(new Error("source unreachable"))
      .mockResolvedValueOnce({ activities: [], list_may_be_incomplete: true });
    const user = mountNeedDate();
    await user.click(
      screen.getByRole("button", { name: "Consultar fecha necesaria en obra" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No se pudieron consultar las actividades",
    );
    await user.click(screen.getByRole("button", { name: "Reintentar" }));
    expect(
      await screen.findByText(/No se encontraron actividades vigentes/),
    ).toBeVisible();
    expect(
      screen.getByText(/Se muestran hasta 20 enlaces recientes/),
    ).toBeVisible();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(mock.needPreview).not.toHaveBeenCalled();
  });

  it("shows unnamed evidence and rechecks the same row after a temporary preview error", async () => {
    mock.needActivities.mockResolvedValue({
      activities: [
        {
          link_event_id: "opaque-event-c",
          activity_name: null,
          activity: null,
          row_locator: "Plan!4",
        },
      ],
      list_may_be_incomplete: false,
    });
    mock.needPreview
      .mockRejectedValueOnce(new Error("source unreachable"))
      .mockResolvedValueOnce({
        needed_on_site: "2026-11-01",
        activity: "H4",
        row_locator: "Plan!4",
      });
    const user = mountNeedDate();
    await user.click(
      screen.getByRole("button", { name: "Consultar fecha necesaria en obra" }),
    );
    const picker = await screen.findByRole("combobox", {
      name: "Actividad enlazada",
    });
    expect(
      screen.getByRole("option", { name: "Actividad sin nombre (Plan!4)" }),
    ).toBeVisible();
    await user.selectOptions(picker, "opaque-event-c");
    expect(screen.getByText("Fila de origen: Plan!4.")).toBeVisible();
    const submit = screen.getByRole("button", { name: "Comprobar fecha" });
    await user.click(submit);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No se pudo comprobar la fecha",
    );
    expect(document.querySelector("time")).not.toBeInTheDocument();
    await user.click(submit);
    expect(
      await screen.findByText(/Cronograma aprobado: H4 · Plan!4/),
    ).toBeVisible();
    expect(mock.needPreview).toHaveBeenCalledTimes(2);
  });
});
