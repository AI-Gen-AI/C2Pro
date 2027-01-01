/**
 * Test Suite ID: TASK-021
 * Route Coverage: the orphan global /documents route redirects to the projects list
 */
import { describe, expect, it, vi } from "vitest";

const redirectMock = vi.hoisted(() =>
  vi.fn((path: string) => {
    throw new Error(`NEXT_REDIRECT:${path}`);
  }),
);

vi.mock("next/navigation", () => ({ redirect: redirectMock }));

import DocumentsPage from "./page";

describe("DocumentsPage", () => {
  it("redirects to /projects instead of calling the API without a token", () => {
    expect(() => DocumentsPage()).toThrow("NEXT_REDIRECT:/projects");
    expect(redirectMock).toHaveBeenCalledWith("/projects");
  });
});
