/**
 * Punto 3 (a): la pantalla de administración del consentimiento de IA.
 *
 * Fija lo que el usuario ve en cada caso: estado leído de la API, acción solo para administradores
 * asignados, y qué pasa cuando no hay ninguna autorización de cliente registrada.
 */
import { fireEvent, renderWithProviders, screen, waitFor } from "@/src/tests/test-utils";
import { describe, expect, it, vi } from "vitest";
import ProjectAiConsentPage from "./page";

const useParamsMock = vi.fn();
const getMock = vi.fn();
const postMock = vi.fn();
const showToastMock = vi.fn();

vi.mock("next/navigation", () => ({
  useParams: () => useParamsMock(),
}));

vi.mock("@/lib/api/client", () => ({
  apiClient: {
    get: (...args: unknown[]) => getMock(...args),
    post: (...args: unknown[]) => postMock(...args),
  },
}));

vi.mock("@/lib/ui/toast", () => ({
  showToast: (...args: unknown[]) => showToastMock(...args),
}));

function state(overrides: Record<string, unknown> = {}) {
  return {
    project_id: "proj-ai-1",
    effective: "never",
    last_decision_kind: null,
    last_decision_at: null,
    last_decision_authorization_ref: null,
    caller_is_project_ai_admin: true,
    available_authorizations: [
      {
        id: "auth-1",
        evidence_locator: "DPA-2026-014#3.2",
        valid_from: "2026-12-01T00:00:00Z",
        valid_until: "2027-12-01T00:00:00Z",
      },
    ],
    assigned_admins: 1,
    ...overrides,
  };
}

describe("ProjectAiConsentPage", () => {
  it("muestra el estado sin autorizar y concede con la autorización elegida", async () => {
    useParamsMock.mockReturnValue({ id: "proj-ai-1" });
    getMock.mockResolvedValue({ data: state() });
    postMock.mockResolvedValue({ data: {} });

    renderWithProviders(<ProjectAiConsentPage />);

    await waitFor(() => expect(screen.getByTestId("project-ai-consent-state")).toHaveTextContent("Sin autorizar"));
    expect(screen.getByTestId("project-ai-consent-help")).toHaveTextContent(/no se analizan/i);
    expect(screen.getByText(/una vez por proyecto, no por documento/i)).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("project-ai-consent-grant"));

    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith("/projects/proj-ai-1/document-ai-authorization/grant", {
        customer_authorization_ref: "auth-1",
      }),
    );
  });

  it("a quien no es administrador le dice a quién pedírselo y no le ofrece acciones", async () => {
    useParamsMock.mockReturnValue({ id: "proj-ai-1" });
    getMock.mockResolvedValue({ data: state({ caller_is_project_ai_admin: false }) });

    renderWithProviders(<ProjectAiConsentPage />);

    await waitFor(() => expect(screen.getByTestId("project-ai-consent-not-admin")).toBeInTheDocument());
    expect(screen.getByTestId("project-ai-consent-not-admin")).toHaveTextContent("proj-ai-1");
    expect(screen.queryByTestId("project-ai-consent-grant")).not.toBeInTheDocument();
  });

  it("sin autorización de cliente registrada explica que la registra operación y no deja conceder", async () => {
    useParamsMock.mockReturnValue({ id: "proj-ai-1" });
    getMock.mockResolvedValue({
      data: state({ available_authorizations: [], assigned_admins: 0 }),
    });

    renderWithProviders(<ProjectAiConsentPage />);

    await waitFor(() => expect(screen.getByTestId("project-ai-consent-no-evidence")).toBeInTheDocument());
    expect(screen.getByTestId("project-ai-consent-grant")).toBeDisabled();
    expect(screen.getByTestId("project-ai-consent-admins")).toHaveTextContent(/no tiene ningún administrador/i);
  });

  it("con la autorización concedida muestra el estado y ofrece revocar", async () => {
    useParamsMock.mockReturnValue({ id: "proj-ai-1" });
    getMock.mockResolvedValue({
      data: state({
        effective: "granted",
        last_decision_kind: "grant",
        last_decision_at: "2026-12-27T17:00:00Z",
      }),
    });

    renderWithProviders(<ProjectAiConsentPage />);

    await waitFor(() => expect(screen.getByTestId("project-ai-consent-state")).toHaveTextContent("Autorizado"));
    expect(screen.getByTestId("project-ai-consent-revoke")).toBeInTheDocument();
  });

  it("si la lectura falla lo dice y ofrece reintentar", async () => {
    useParamsMock.mockReturnValue({ id: "proj-ai-1" });
    getMock.mockRejectedValueOnce(new Error("boom"));

    renderWithProviders(<ProjectAiConsentPage />);

    await waitFor(() => expect(screen.getByTestId("project-ai-consent-error")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: /volver a intentar/i })).toBeInTheDocument();
  });
  it("en un proyecto sintético sin historial dice que no necesita autorización de cliente", async () => {
    useParamsMock.mockReturnValue({ id: "proj-ai-1" });
    getMock.mockResolvedValue({
      data: state({
        effective: "synthetic",
        synthetic_declared: true,
        synthetic_declared_at: "2027-01-01T09:00:00Z",
        synthetic_declared_by: "ops:g2",
      }),
    });

    renderWithProviders(<ProjectAiConsentPage />);

    await waitFor(() =>
      expect(screen.getByTestId("project-ai-consent-synthetic")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("project-ai-consent-state")).toHaveTextContent("Proyecto sintético");
    expect(screen.getByTestId("project-ai-consent-help")).toHaveTextContent(
      /sin autorización de cliente/i,
    );
    expect(screen.getByTestId("project-ai-consent-synthetic")).toHaveTextContent(
      /no necesita autorización de cliente/i,
    );
    expect(screen.getByTestId("project-ai-consent-synthetic")).toHaveTextContent("ops:g2");
    // La marca no es un permiso para subir datos reales.
    expect(screen.getByTestId("project-ai-consent-synthetic-no-real-data")).toHaveTextContent(
      /no subas documentos reales/i,
    );
  });

  it("con historial de cliente la marca no exime y la pantalla lo dice", async () => {
    useParamsMock.mockReturnValue({ id: "proj-ai-1" });
    getMock.mockResolvedValue({
      data: state({
        effective: "revoked",
        last_decision_kind: "revoke",
        last_decision_at: "2027-01-01T10:00:00Z",
        synthetic_declared: true,
        synthetic_declared_at: "2027-01-01T09:00:00Z",
        synthetic_declared_by: "ops:g2",
      }),
    });

    renderWithProviders(<ProjectAiConsentPage />);

    await waitFor(() =>
      expect(screen.getByTestId("project-ai-consent-state")).toHaveTextContent("Revocado"),
    );
    expect(screen.getByTestId("project-ai-consent-synthetic")).toHaveTextContent(
      /la marca no exime/i,
    );
    expect(screen.queryByTestId("project-ai-consent-synthetic-no-real-data")).not.toBeInTheDocument();
    expect(screen.getByTestId("project-ai-consent-help")).toHaveTextContent(/no se analizan/i);
  });
});
