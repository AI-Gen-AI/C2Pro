/**
 * Test Suite ID: TASK-1347
 * Route Coverage: the global /evidence route redirects to the projects list
 */
import { describe, expect, it, vi } from "vitest";

const redirectMock = vi.hoisted(() =>
  vi.fn((path: string) => {
    throw new Error(`NEXT_REDIRECT:${path}`);
  }),
);

vi.mock("next/navigation", () => ({ redirect: redirectMock }));

import EvidencePage from "./page";

describe("EvidencePage", () => {
  it("redirects to /projects: evidence review is organised per project", () => {
    expect(() => EvidencePage()).toThrow("NEXT_REDIRECT:/projects");
    expect(redirectMock).toHaveBeenCalledWith("/projects");
  });
});
