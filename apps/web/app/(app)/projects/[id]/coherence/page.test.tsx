/**
 * Test Suite ID: TASK-021
 * Route Coverage: project coherence page uses fetch-safe service loaders
 */
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { describe, expect, it, vi, beforeEach } from "vitest";
import ProjectCoherencePage from "./page";

const getCoherenceDashboardMock = vi.fn();
const getTokenMock = vi.fn();

vi.mock("@/lib/api/services/dashboard", () => ({
  getDashboardSummary: (...args: unknown[]) => getCoherenceDashboardMock(...args),
}));

vi.mock("@clerk/nextjs/server", () => ({
  auth: async () => ({
    getToken: getTokenMock,
  }),
}));

vi.mock("@/components/coherence/CoherenceClient", () => ({
  CoherenceClient: ({ summary }: { summary: { coherence_score: number } }) => (
    <div>Coherence summary {summary.coherence_score}</div>
  ),
}));

vi.mock("@/components/coherence/CoherenceNotReadyCard", () => ({
  CoherenceNotReadyCard: ({ projectId }: { projectId: string }) => <div>Coherencia sin datos para {projectId}</div>,
}));

vi.mock("./coherence-actions", () => ({
  CoherenceActions: ({ projectId }: { projectId: string }) => (
    <div>Coherence actions for {projectId}</div>
  ),
}));

describe("ProjectCoherencePage", () => {
  beforeEach(() => {
    getCoherenceDashboardMock.mockReset();
    getTokenMock.mockReset();
    getTokenMock.mockResolvedValue("clerk-server-token");
  });

  it("loads coherence data through the dashboard service with the Clerk server token", async () => {
    getCoherenceDashboardMock.mockResolvedValue({
      project_id: "proj-1",
      tenant_id: "tenant-1",
      coherence_score: 87,
      global_score: 87,
      sub_scores: { BUDGET: 84 },
      weights_used: { BUDGET: 0.3 },
      alert_count: 2,
      document_count: 4,
      methodology_version: "v1",
      last_updated: null,
    });

    renderWithProviders(await ProjectCoherencePage({ params: Promise.resolve({ id: "proj-1" }) }));

    expect(getCoherenceDashboardMock).toHaveBeenCalledWith("proj-1", {
      server: true,
      headers: {
        Authorization: "Bearer clerk-server-token",
      },
    });
    expect(screen.getByText(/coherence summary 87/i)).toBeInTheDocument();
  });

  it("shows a session message, not the missing-documents card, when no Clerk token is available", async () => {
    getTokenMock.mockResolvedValue(null);

    renderWithProviders(await ProjectCoherencePage({ params: Promise.resolve({ id: "proj-1" }) }));

    expect(getCoherenceDashboardMock).not.toHaveBeenCalled();
    expect(screen.getByTestId("coherence-no-session")).toHaveTextContent(
      /no hemos podido verificar tu sesión/i,
    );
    expect(screen.getByRole("link", { name: /iniciar sesión/i })).toHaveAttribute(
      "href",
      "/sign-in",
    );
    expect(screen.queryByText(/coherencia sin datos para proj-1/i)).not.toBeInTheDocument();
  });

  it("treats a 401 from the API as a session problem too", async () => {
    getCoherenceDashboardMock.mockRejectedValue(
      Object.assign(new Error("Not authenticated"), { status: 401 }),
    );

    renderWithProviders(await ProjectCoherencePage({ params: Promise.resolve({ id: "proj-1" }) }));

    expect(screen.getByTestId("coherence-no-session")).toBeInTheDocument();
    expect(screen.queryByText(/coherencia sin datos para proj-1/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/no se han podido cargar los datos/i)).not.toBeInTheDocument();
  });

  it("still shows the missing-documents card when the session is fine but there is no summary", async () => {
    getCoherenceDashboardMock.mockResolvedValue(null);

    renderWithProviders(await ProjectCoherencePage({ params: Promise.resolve({ id: "proj-1" }) }));

    expect(screen.queryByTestId("coherence-no-session")).not.toBeInTheDocument();
    expect(screen.getByText(/coherencia sin datos para proj-1/i)).toBeInTheDocument();
  });

  it("explains a server timeout in Spanish", async () => {
    getCoherenceDashboardMock.mockRejectedValue(
      Object.assign(new Error("x"), { name: "RequestTimeoutError" }),
    );

    renderWithProviders(await ProjectCoherencePage({ params: Promise.resolve({ id: "proj-1" }) }));

    expect(screen.getByText(/el servidor tarda en responder/i)).toBeInTheDocument();
  });

  it("shows the backend error banner when coherence loading fails", async () => {
    getCoherenceDashboardMock.mockRejectedValue(new Error("coherence offline"));

    renderWithProviders(await ProjectCoherencePage({ params: Promise.resolve({ id: "proj-1" }) }));

    // The raw (English) error text is never shown; the message is Spanish.
    expect(screen.getByText(/no se han podido cargar los datos de coherencia/i)).toBeInTheDocument();
    expect(screen.queryByText(/coherence offline/i)).not.toBeInTheDocument();
  });
});
