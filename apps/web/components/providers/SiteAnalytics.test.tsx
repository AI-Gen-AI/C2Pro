/**
 * Test Suite ID: WEB-00-C2P-04
 * Backlog Task: WEB-00
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SiteAnalytics } from "./SiteAnalytics";

let pathname = "/";

vi.mock("next/navigation", () => ({ usePathname: () => pathname }));
vi.mock("@vercel/analytics/next", () => ({
  Analytics: () => <div data-testid="analytics" />,
}));

afterEach(cleanup);

describe("WEB-00-C2P-04 SiteAnalytics", () => {
  it.each(["/", "/en"])("loads on %s", (path) => {
    pathname = path;
    render(<SiteAnalytics />);
    expect(screen.getByTestId("analytics")).toBeInTheDocument();
  });

  it.each(["/dashboard", "/projects/1", "/sign-in", "/demo/coherence-v1"])(
    "never loads on %s",
    (path) => {
      pathname = path;
      render(<SiteAnalytics />);
      expect(screen.queryByTestId("analytics")).not.toBeInTheDocument();
    },
  );
});
