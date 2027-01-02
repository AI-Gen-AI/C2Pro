/**
 * Test Suite ID: TASK-1423
 * Route Coverage: canonical dashboard route parity
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, renderWithProviders, screen, waitFor } from "@/src/tests/test-utils";
import AppDashboardPage from "./page";

const getProjectsMock = vi.fn();
const getSummaryMock = vi.fn();
const useAuthStoreMock = vi.fn();
const replaceMock = vi.fn();
const pushMock = vi.fn();
const useAuthMock = vi.fn();

const startSampleProjectMutateMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: replaceMock,
    push: pushMock,
  }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/lib/api/generated/frontend-support/frontend-support", () => ({
  useStartSampleProjectApiV1OnboardingSampleProjectStartPost: () => ({
    mutateAsync: startSampleProjectMutateMock,
    isPending: false,
  }),
}));

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => useAuthMock(),
}));

vi.mock("@/stores/auth", () => ({
  useAuthStore: (selector: (state: { token: string | null }) => unknown) =>
    useAuthStoreMock(selector),
}));

vi.mock("@/lib/api/services/dashboard", () => ({
  listProjects: (...args: unknown[]) => getProjectsMock(...args),
  getDashboardSummary: (...args: unknown[]) => getSummaryMock(...args),
}));

vi.mock("@/components/coherence/DashboardClient", () => ({
  DashboardClient: ({ projectName }: { projectName: string }) => (
    <div>Dashboard for {projectName}</div>
  ),
}));

describe("AppDashboardPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useAuthMock.mockReturnValue({
      isAuthenticated: true,
      isLoading: false,
      userRole: null,
    });
  });

  it("shows a route back to the projects list from the portfolio overview", async () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "token-123" }),
    );
    getProjectsMock.mockResolvedValue([
      { id: "project-1", name: "Alpha Project" },
    ]);
    getSummaryMock.mockResolvedValue({
      coherence_score: 91,
      sub_scores: { BUDGET: 88 },
      weights_used: { BUDGET: 0.3 },
      alert_count: 2,
      document_count: 4,
      last_updated: null,
    });

    renderWithProviders(<AppDashboardPage />);

    await waitFor(() => {
      expect(getProjectsMock).toHaveBeenCalledTimes(1);
      expect(getSummaryMock).toHaveBeenCalledWith("project-1");
    });

    expect(
      screen.getByRole("link", { name: /volver a proyectos/i }),
    ).toHaveAttribute("href", "/projects");
  });

  it("shows a guided empty state with Create project CTA when no projects exist", async () => {
    sessionStorage.setItem("s3-11-onboarding-preference", JSON.stringify({ dismissed: true, resumeLater: false }));
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "token-123" }),
    );
    getProjectsMock.mockResolvedValue([]);

    renderWithProviders(<AppDashboardPage />);

    await waitFor(() => {
      expect(getProjectsMock).toHaveBeenCalledTimes(1);
    });

    expect(screen.getByText(/aún no hay proyectos/i)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /crear proyecto/i }),
    ).toHaveAttribute("href", "/projects");
  });

  it("shows onboarding entry when no projects exist and onboarding is not dismissed", async () => {
    sessionStorage.clear();
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "token-123" }),
    );
    getProjectsMock.mockResolvedValue([]);

    renderWithProviders(<AppDashboardPage />);

    await waitFor(() => {
      expect(getProjectsMock).toHaveBeenCalledTimes(1);
    });

    expect(screen.getByRole("heading", { name: /empieza con tu proyecto/i })).toBeInTheDocument();
    // El comprador nuevo tiene que poder crear SU proyecto desde la primera pantalla, sin descartar
    // la bienvenida ni pasar por el proyecto de ejemplo.
    expect(
      screen.getByRole("button", { name: /crear mi proyecto/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /ver un proyecto de ejemplo/i }),
    ).toBeInTheDocument();
  });

  it("lleva al asistente de creación cuando el comprador nuevo pulsa crear su proyecto", async () => {
    sessionStorage.clear();
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "token-123" }),
    );
    getProjectsMock.mockResolvedValue([]);

    renderWithProviders(<AppDashboardPage />);

    await waitFor(() => {
      expect(getProjectsMock).toHaveBeenCalledTimes(1);
    });

    fireEvent.click(screen.getByTestId("first-session-create-project"));

    expect(pushMock).toHaveBeenCalledWith("/projects?create=1");
  });

  it("does not show the Create CTA empty state when projects load successfully", async () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "token-123" }),
    );
    getProjectsMock.mockResolvedValue([
      { id: "project-1", name: "Alpha Project" },
    ]);
    getSummaryMock.mockResolvedValue({
      coherence_score: 91,
      sub_scores: { BUDGET: 88 },
      weights_used: { BUDGET: 0.3 },
      alert_count: 2,
      document_count: 4,
      last_updated: null,
    });

    renderWithProviders(<AppDashboardPage />);

    await waitFor(() => {
      expect(getSummaryMock).toHaveBeenCalledWith("project-1");
    });

    expect(screen.queryByText(/aún no hay proyectos/i)).not.toBeInTheDocument();
  });

  it("shows the load error box for real failures, not the zero-projects state", async () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "token-123" }),
    );
    getProjectsMock.mockRejectedValue(new Error("Network down"));

    renderWithProviders(<AppDashboardPage />);

    await waitFor(() => {
      expect(
        screen.getByText(/no se pudieron cargar los datos del panel/i),
      ).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /reintentar/i })).toBeInTheDocument();

    expect(
      screen.queryByRole("link", { name: /crear proyecto/i }),
    ).not.toBeInTheDocument();
  });

  it.each(["c2pro_admin", "tenant_admin"])(
    "does not redirect %s to non-existent /admin routes and loads the dashboard",
    async (userRole) => {
      useAuthMock.mockReturnValue({
        isAuthenticated: true,
        isLoading: false,
        userRole,
      });
      useAuthStoreMock.mockImplementation(
        (selector: (state: { token: string | null }) => unknown) =>
          selector({ token: "token-123" }),
      );
      getProjectsMock.mockResolvedValue([]);

      renderWithProviders(<AppDashboardPage />);

      await waitFor(() => {
        expect(getProjectsMock).toHaveBeenCalledTimes(1);
      });
      expect(replaceMock).not.toHaveBeenCalled();
    },
  );

  it("retries the load from the error box", async () => {
    useAuthStoreMock.mockImplementation(
      (selector: (state: { token: string | null }) => unknown) =>
        selector({ token: "token-123" }),
    );
    getProjectsMock.mockRejectedValueOnce(new Error("Network down"));
    getProjectsMock.mockResolvedValueOnce([]);
    sessionStorage.setItem(
      "s3-11-onboarding-preference",
      JSON.stringify({ dismissed: true, resumeLater: false }),
    );

    renderWithProviders(<AppDashboardPage />);

    const retry = await screen.findByRole("button", { name: /reintentar/i });
    retry.click();

    await waitFor(() => {
      expect(getProjectsMock).toHaveBeenCalledTimes(2);
    });
  });
});
