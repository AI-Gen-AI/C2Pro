/**
 * Test Suite ID: TASK-1467
 * Coverage: project header resolves live project names instead of route ids, and shows the
 * synthetic-project mark (ADR-038) so a test project reads as one on every page.
 */
import { describe, expect, it, vi } from "vitest";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { ProjectHeaderCard } from "./ProjectHeaderCard";

const useProjectMock = vi.fn();
const useProjectSyntheticMarkMock = vi.fn();

vi.mock("@/hooks/useProject", () => ({
  useProject: (...args: unknown[]) => useProjectMock(...args),
}));

vi.mock("@/hooks/useProjectSyntheticMark", () => ({
  useProjectSyntheticMark: (...args: unknown[]) => useProjectSyntheticMarkMock(...args),
}));

describe("ProjectHeaderCard", () => {
  it("renders the fetched project name for the requested project", () => {
    useProjectMock.mockReturnValue({
      data: {
        id: "proj_real_001",
        name: "Atlas Ridge",
      },
    });
    useProjectSyntheticMarkMock.mockReturnValue({ data: { synthetic_declared: false } });

    renderWithProviders(<ProjectHeaderCard projectId="proj_real_001" />);

    expect(screen.getByText("Atlas Ridge")).toBeInTheDocument();
    expect(screen.queryByText("proj_real_001")).not.toBeInTheDocument();
    expect(screen.queryByTestId("project-synthetic-badge")).not.toBeInTheDocument();
    expect(useProjectMock).toHaveBeenCalledWith("proj_real_001");
  });

  it("marks a synthetic project as such in the header", () => {
    useProjectMock.mockReturnValue({ data: { id: "proj_test_001", name: "Prueba E2E" } });
    useProjectSyntheticMarkMock.mockReturnValue({
      data: { synthetic_declared: true, synthetic_declared_at: "2027-01-01T09:00:00Z" },
    });

    renderWithProviders(<ProjectHeaderCard projectId="proj_test_001" />);

    expect(screen.getByTestId("project-synthetic-badge")).toHaveTextContent("Proyecto sintético");
  });
});
