/**
 * Test Suite ID: TASK-1467
 * Coverage: project header resolves live project names instead of route ids
 */
import { describe, expect, it, vi } from "vitest";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import { ProjectHeaderCard } from "./ProjectHeaderCard";

const useProjectMock = vi.fn();

vi.mock("@/hooks/useProject", () => ({
  useProject: (...args: unknown[]) => useProjectMock(...args),
}));

describe("ProjectHeaderCard", () => {
  it("renders the fetched project name for the requested project", () => {
    useProjectMock.mockReturnValue({
      data: {
        id: "proj_real_001",
        name: "Atlas Ridge",
      },
    });

    renderWithProviders(<ProjectHeaderCard projectId="proj_real_001" />);

    expect(screen.getByText("Atlas Ridge")).toBeInTheDocument();
    expect(screen.queryByText("proj_real_001")).not.toBeInTheDocument();
    expect(useProjectMock).toHaveBeenCalledWith("proj_real_001");
  });
});
