/**
 * Test Suite ID: TASK-1258
 * Route Coverage: Alerts analytics dashboard
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, renderWithProviders, screen, waitFor, within } from "@/src/tests/test-utils";
import AlertsPage from "./page";

const useAlertsMock = vi.fn();
const getAlertWorkspaceSettingsMock = vi.fn();
const saveAlertWorkspaceSettingsMock = vi.fn();
const bulkResolveAlertsMock = vi.fn();

vi.mock("@/hooks/useAlerts", () => ({
  useAlerts: () => useAlertsMock(),
}));

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    getAlertWorkspaceSettings: (...args: unknown[]) => getAlertWorkspaceSettingsMock(...args),
    saveAlertWorkspaceSettings: (...args: unknown[]) => saveAlertWorkspaceSettingsMock(...args),
    bulkResolveAlerts: (...args: unknown[]) => bulkResolveAlertsMock(...args),
  };
});

describe("AlertsPage analytics dashboard", () => {
  beforeEach(() => {
    localStorage.clear();
    useAlertsMock.mockReset();
    getAlertWorkspaceSettingsMock.mockReset();
    saveAlertWorkspaceSettingsMock.mockReset();
    bulkResolveAlertsMock.mockReset();
    getAlertWorkspaceSettingsMock.mockResolvedValue(null);
    saveAlertWorkspaceSettingsMock.mockImplementation(
      async (payload: unknown) => payload,
    );
    bulkResolveAlertsMock.mockResolvedValue({
      processedCount: 2,
      alertIds: ["a-1", "a-2"],
      status: "Resolved",
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("tracks SLA status and flags overdue alerts from API-backed due dates", async () => {
    vi.spyOn(Date, "now").mockReturnValue(
      new Date("2026-04-01T12:00:00Z").getTime(),
    );

    useAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "a-1",
          severity: "Critical",
          type: "Schedule",
          title: "Date mismatch",
          description: "Contract and schedule diverge",
          project: "Hospital Central",
          status: "Open",
          created_at: "2026-04-01T08:30:00Z",
          sla_due_at: "2026-04-01T10:30:00Z",
          sla_policy_name: "Critical Response Window",
        },
        {
          id: "a-2",
          severity: "High",
          type: "Budget",
          title: "Budget overrun risk",
          description: "Procurement package exceeds forecast",
          project: "Hospital Central",
          status: "In Progress",
          created_at: "2026-03-31T02:00:00Z",
          sla_due_at: "2026-04-01T02:00:00Z",
          sla_policy_name: "High Priority Follow-up",
        },
        {
          id: "a-3",
          severity: "Medium",
          type: "Stakeholder",
          title: "Missing approval",
          description: "Owner missing for review gate",
          project: "Port Expansion",
          status: "Resolved",
          created_at: "2026-03-30T12:00:00Z",
          sla_due_at: "2026-04-01T13:00:00Z",
          sla_policy_name: "Medium Review Window",
        },
      ],
      loading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);

    await waitFor(() => {
      expect(screen.getByLabelText("Incumplimientos de SLA")).toHaveTextContent(
        "2 vencidas",
      );
    });
    expect(screen.getByText("Vence el 2026-04-01 10:30 UTC")).toBeInTheDocument();
    expect(screen.getByText("Vencido hace 10 h")).toBeInTheDocument();
    expect(screen.getByText("Resuelto dentro del SLA")).toBeInTheDocument();
  });

  it(
    "configures email and Slack alert subscriptions through the API-backed workspace settings",
    async () => {
    useAlertsMock.mockReturnValue({
      alerts: [],
      loading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);

    expect(screen.getByText("Sin suscripciones activas")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Suscripciones" }));

    const subscriptionsDialog = screen.getByRole("dialog", {
      name: /suscripciones a alertas/i,
    });
    expect(subscriptionsDialog).toHaveClass("bg-background/95");
    expect(subscriptionsDialog).toHaveClass("shadow-2xl");
    expect(screen.getByText("Suscripciones a alertas")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/correo de notificación/i), {
      target: { value: "pm@c2pro.test" },
    });
    fireEvent.change(screen.getByLabelText(/canal de slack/i), {
      target: { value: "#project-alerts" },
    });
    fireEvent.click(screen.getByRole("button", { name: /activar las notificaciones por correo/i }));
    fireEvent.click(screen.getByRole("button", { name: /activar las notificaciones en slack/i }));
    fireEvent.click(screen.getByRole("button", { name: /guardar suscripciones/i }));

    await waitFor(() => {
      expect(saveAlertWorkspaceSettingsMock).toHaveBeenCalledWith(
        expect.objectContaining({
          subscriptions: expect.objectContaining({
            emailEnabled: true,
            emailAddress: "pm@c2pro.test",
            slackEnabled: true,
            slackChannel: "#project-alerts",
          }),
        }),
      );
    });
    expect(screen.getByText("2 suscripciones activas")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Suscripciones" }));

    expect(screen.getByDisplayValue("pm@c2pro.test")).toBeInTheDocument();
    expect(screen.getByDisplayValue("#project-alerts")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /desactivar las notificaciones por correo/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /desactivar las notificaciones en slack/i }),
    ).toBeInTheDocument();
    },
    10000,
  );

  it("loads alert rules from the API and persists saved rule configuration through the API", async () => {
    useAlertsMock.mockReturnValue({
      alerts: [],
      loading: false,
      error: null,
    });
    getAlertWorkspaceSettingsMock.mockResolvedValue({
      rules: [
        {
          id: "schedule-drift",
          name: "Schedule Drift",
          description: "Flag delivery plans that move beyond the accepted response window.",
          enabled: false,
          threshold: 5,
          severity: "Critical",
        },
        {
          id: "budget-deviation",
          name: "Budget Deviation",
          description: "Raise an alert when committed cost exposure exceeds the allowed variance.",
          enabled: true,
          threshold: 10,
          severity: "High",
        },
        {
          id: "approval-gap",
          name: "Approval Gap",
          description: "Escalate missing ownership or sign-off on required workflow gates.",
          enabled: true,
          threshold: 3,
          severity: "Medium",
        },
      ],
      subscriptions: {
        emailEnabled: false,
        emailAddress: "",
        slackEnabled: false,
        slackChannel: "",
      },
    });

    renderWithProviders(<AlertsPage />);

    await waitFor(() => {
      expect(screen.getByText("2 reglas activas")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Reglas de alerta" }));

    const rulesDialog = screen.getByRole("dialog", {
      name: /personalizar las reglas de alerta/i,
    });
    expect(rulesDialog).toHaveClass("bg-background/95");
    expect(rulesDialog).toHaveClass("shadow-2xl");
    expect(screen.getByText("Personalizar las reglas de alerta")).toBeInTheDocument();
    expect(screen.getByText("Schedule Drift")).toBeInTheDocument();
    expect(screen.getByDisplayValue("5")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /activar desviación del cronograma/i }));
    fireEvent.change(screen.getByLabelText(/umbral de desviación del cronograma/i), {
      target: { value: "4" },
    });
    fireEvent.click(screen.getByRole("button", { name: /guardar reglas/i }));

    await waitFor(() => {
      expect(saveAlertWorkspaceSettingsMock).toHaveBeenCalledWith(
        expect.objectContaining({
          rules: expect.arrayContaining([
            expect.objectContaining({
              id: "schedule-drift",
              enabled: true,
              threshold: 4,
            }),
          ]),
        }),
      );
    });
    expect(screen.getByText("3 reglas activas")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Reglas de alerta" }));

    expect(screen.getByRole("button", { name: /desactivar desviación del cronograma/i })).toBeInTheDocument();
    expect(screen.getByDisplayValue("4")).toBeInTheDocument();
  });

  it("renders severity and status analytics summaries from alert data", () => {
    useAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "a-1",
          severity: "Critical",
          type: "Schedule",
          title: "Date mismatch",
          description: "Contract and schedule diverge",
          project: "Hospital Central",
          status: "Open",
        },
        {
          id: "a-2",
          severity: "High",
          type: "Budget",
          title: "Budget overrun risk",
          description: "Procurement package exceeds forecast",
          project: "Hospital Central",
          status: "In Progress",
        },
        {
          id: "a-3",
          severity: "Medium",
          type: "Stakeholder",
          title: "Missing approval",
          description: "Owner missing for review gate",
          project: "Port Expansion",
          status: "Resolved",
        },
      ],
      loading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);

    expect(screen.getByLabelText("Críticas")).toHaveTextContent("1 activas");
    expect(screen.getByLabelText("Críticas")).toHaveClass("rounded-2xl");
    expect(screen.getByLabelText("Alertas abiertas")).toHaveTextContent(
      "2 requieren acción ahora",
    );
    expect(screen.getByLabelText("Proyecto más afectado")).toHaveTextContent(
      "Hospital Central",
    );
    expect(screen.getByLabelText("Proyecto más afectado")).toHaveTextContent(
      "2 alertas en el ámbito actual",
    );
  });

  it("opens alert templates and previews the selected workflow", () => {
    useAlertsMock.mockReturnValue({
      alerts: [],
      loading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);

    fireEvent.click(screen.getByRole("button", { name: "Plantillas de alerta" }));

    const templatesDialog = screen.getByRole("dialog", {
      name: /plantillas de alerta/i,
    });
    expect(templatesDialog).toHaveClass("bg-background/95");
    expect(templatesDialog).toHaveClass("shadow-2xl");
    expect(
      screen.getByText("Parte de una plantilla de respuesta a alertas"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Escalado a dirección/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Revisión de cumplimiento/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Recuperación del SLA/ }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Revisión de cumplimiento/ }));

    expect(
      screen.getByRole("heading", { name: "Revisión de cumplimiento" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Prepara una revisión de subsanación de cumplimiento entre proyectos."),
    ).toBeInTheDocument();
    expect(screen.getByText("Auditoría de cobertura")).toBeInTheDocument();
    expect(screen.getByText("Registro regulatorio")).toBeInTheDocument();
  });

  it(
    "applies dynamic resolution validation rules based on alert severity",
    () => {
    useAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "a-1",
          severity: "Critical",
          type: "Schedule",
          title: "Date mismatch",
          description: "Contract and schedule diverge",
          project: "Hospital Central",
          status: "Open",
        },
        {
          id: "a-2",
          severity: "Medium",
          type: "Budget",
          title: "Forecast drift",
          description: "Budget signal needs review",
          project: "Port Expansion",
          status: "Open",
        },
      ],
      loading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);

    fireEvent.click(screen.getAllByRole("button", { name: /resolver la alerta/i })[0]);

    const resolveDialog = screen.getByRole("dialog", {
      name: /resolver la alerta/i,
    });
    expect(resolveDialog).toHaveClass("bg-background/95");
    expect(resolveDialog).toHaveClass("shadow-2xl");
    expect(screen.getByText("Resolver la alerta")).toBeInTheDocument();
    expect(screen.getByText(/las alertas de severidad crítica exigen notas de resolución detalladas/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/causa raíz/i)).toBeInTheDocument();
    expect(
      screen.getByLabelText(/he revisado la evidencia y confirmo que esta alerta se puede resolver/i),
    ).toBeInTheDocument();

    const confirmResolutionButton = screen.getByRole("button", {
      name: /confirmar resolución/i,
    });
    expect(confirmResolutionButton).toBeDisabled();

    fireEvent.change(screen.getByLabelText(/notas de resolución/i), {
      target: { value: "Too short" },
    });
    expect(confirmResolutionButton).toBeDisabled();

    fireEvent.change(screen.getByLabelText(/notas de resolución/i), {
      target: {
        value:
          "Reviewed source evidence, aligned owners, and documented a complete mitigation path for the issue.",
      },
    });
    fireEvent.click(
      screen.getByLabelText(
        /he revisado la evidencia y confirmo que esta alerta se puede resolver/i,
      ),
    );
    fireEvent.click(screen.getByRole("combobox", { name: /causa raíz/i }));
    fireEvent.click(screen.getByRole("option", { name: /retraso del cronograma/i }));

    expect(confirmResolutionButton).not.toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /cancelar/i }));

    fireEvent.click(screen.getAllByRole("button", { name: /resolver la alerta/i })[1]);

    expect(
      screen.queryByLabelText(/he revisado la evidencia y confirmo que esta alerta se puede resolver/i),
    ).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/causa raíz/i)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/notas de resolución/i), {
      target: { value: "Validated with project owner." },
    });
    expect(
      screen.getByRole("button", { name: /confirmar resolución/i }),
    ).not.toBeDisabled();
    },
    10000,
  );

  it("opens a lateral detail sheet for the selected alert", () => {
    useAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "a-1",
          severity: "Critical",
          type: "Schedule",
          title: "Date mismatch",
          description: "Contract and schedule diverge",
          project: "Hospital Central",
          status: "Open",
          created_at: "2026-04-01T08:30:00Z",
        },
      ],
      loading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);

    fireEvent.click(screen.getByRole("button", { name: /ver la alerta a-1/i }));

    const detailDialog = screen.getByRole("dialog", { name: /detalle de la alerta/i });

    expect(detailDialog).toHaveClass("bg-background/95");
    expect(detailDialog).toHaveClass("shadow-2xl");
    expect(within(detailDialog).getByText("Date mismatch")).toBeInTheDocument();
    expect(
      within(detailDialog).getByText("Contract and schedule diverge"),
    ).toBeInTheDocument();
    expect(within(detailDialog).getByText("Hospital Central")).toBeInTheDocument();
    expect(within(detailDialog).getByText("Schedule")).toBeInTheDocument();
    expect(
      within(detailDialog).getByText(/creada el 2026-04-01 08:30 utc/i),
    ).toBeInTheDocument();
    expect(
      within(detailDialog).getByText(/severidad: crítica/i),
    ).toBeInTheDocument();
    expect(within(detailDialog).getByText(/estado: open/i)).toBeInTheDocument();
  });

  it("supports bulk resolve actions through the backend batch endpoint", async () => {
    useAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "a-1",
          severity: "High",
          type: "Schedule",
          title: "Date mismatch",
          description: "Contract and schedule diverge",
          project: "Hospital Central",
          status: "Open",
        },
        {
          id: "a-2",
          severity: "Medium",
          type: "Budget",
          title: "Forecast drift",
          description: "Budget signal needs review",
          project: "Port Expansion",
          status: "Open",
        },
      ],
      loading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);

    fireEvent.click(screen.getByRole("checkbox", { name: /seleccionar la alerta a-1/i }));
    fireEvent.click(screen.getByRole("checkbox", { name: /seleccionar la alerta a-2/i }));

    expect(screen.getByText(/2 alertas seleccionadas/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /resolver en bloque/i }));

    const bulkResolveDialog = screen.getByRole("dialog", {
      name: /resolver alertas en bloque/i,
    });

    expect(bulkResolveDialog).toHaveClass("bg-background/95");
    expect(bulkResolveDialog).toHaveClass("shadow-2xl");
    expect(
      within(bulkResolveDialog).getByText((_, element) =>
        element?.textContent === "2 alertas seleccionadas",
      ),
    ).toBeInTheDocument();
    expect(
      within(bulkResolveDialog).getByText(/mayor severidad de la selección: alta/i),
    ).toBeInTheDocument();

    const confirmResolutionButton = within(bulkResolveDialog).getByRole("button", {
      name: /confirmar resolución/i,
    });
    expect(confirmResolutionButton).toBeDisabled();

    fireEvent.change(within(bulkResolveDialog).getByLabelText(/notas de resolución/i), {
      target: {
        value:
          "Validated the impacted alerts, aligned remediation owners, and documented the grouped recovery actions.",
      },
    });
    fireEvent.click(
      within(bulkResolveDialog).getByLabelText(
        /he revisado la evidencia y confirmo que esta alerta se puede resolver/i,
      ),
    );
    fireEvent.click(within(bulkResolveDialog).getByRole("combobox", { name: /causa raíz/i }));
    fireEvent.click(screen.getByRole("option", { name: /retraso del cronograma/i }));

    expect(confirmResolutionButton).not.toBeDisabled();
    fireEvent.click(confirmResolutionButton);

    await waitFor(() => {
      expect(bulkResolveAlertsMock).toHaveBeenCalledWith({
        alertIds: ["a-1", "a-2"],
        resolution: "Validated the impacted alerts, aligned remediation owners, and documented the grouped recovery actions.",
        rootCause: "schedule_delay",
      });
    });

    expect(screen.queryByText(/2 alertas seleccionadas/i)).not.toBeInTheDocument();
    expect(screen.getAllByText("Resolved").length).toBeGreaterThanOrEqual(2);
  });

  it("filters alerts by project id or name, type, and severity", async () => {
    useAlertsMock.mockReturnValue({
      alerts: [
        {
          id: "a-1",
          project_id: "proj-1",
          severity: "Critical",
          type: "Legal",
          title: "Penalty risk",
          description: "Clause mismatch",
          project: "Hospital Central",
          status: "Open",
        },
        {
          id: "a-2",
          project_id: "proj-2",
          severity: "High",
          type: "Schedule",
          title: "Delay forecast",
          description: "Activity slip",
          project: "Port Expansion",
          status: "Open",
        },
      ],
      loading: false,
      error: null,
    });

    renderWithProviders(<AlertsPage />);

    expect(screen.getByRole("combobox", { name: /filtro por proyecto/i })).toHaveClass("rounded-xl");
    expect(screen.getByRole("button", { name: /ver la alerta a-1/i })).toHaveClass("rounded-xl");

    fireEvent.change(screen.getByPlaceholderText(/buscar alertas/i), {
      target: { value: "proj-1" },
    });

    expect(screen.getByText("Penalty risk")).toBeInTheDocument();
    expect(screen.queryByText("Delay forecast")).not.toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText(/buscar alertas/i), {
      target: { value: "hospital" },
    });

    expect(screen.getByText("Penalty risk")).toBeInTheDocument();
    expect(screen.queryByText("Delay forecast")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("combobox", { name: /filtro por tipo/i }));
    fireEvent.click(screen.getByRole("option", { name: /^legal$/i }));
    fireEvent.click(screen.getByRole("combobox", { name: /filtro por severidad/i }));
    fireEvent.click(screen.getByRole("option", { name: /^crítica$/i }));

    expect(screen.getByText("Penalty risk")).toBeInTheDocument();
    expect(screen.queryByText("Delay forecast")).not.toBeInTheDocument();
  }, 10000);
});
