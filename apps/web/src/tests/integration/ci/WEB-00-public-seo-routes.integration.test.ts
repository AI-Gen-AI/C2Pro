/**
 * Test Suite ID: WEB-00-C2P-02
 * Backlog Task: WEB-00
 */
import { describe, expect, it, vi } from "vitest";

vi.mock("@clerk/nextjs/server", () => ({
  clerkMiddleware: (handler: unknown) => handler,
  createRouteMatcher: () => () => false,
}));

describe("WEB-00 - SEO metadata routes bypass the Clerk proxy", () => {
  it.each([
    "/robots.txt",
    "/sitemap.xml",
    "/opengraph-image",
    "/_vercel/insights/view",
    "/_vercel/insights/script.js",
  ])(
    "leaves %s out of the proxy matcher",
    async (path) => {
      const { config } = await import("@/proxy");
      expect(new RegExp(`^${config.matcher[0]}$`).test(path)).toBe(false);
    },
  );

  it.each([
    "/dashboard",
    "/projects",
    "/projects/1/documents",
    "/api/projects",
    "/robots.txt/projects",
    "/sitemap.xml/projects",
    "/opengraph-image/projects",
    "/_vercelx/projects",
  ])("still protects %s", async (path) => {
    const { config } = await import("@/proxy");
    expect(new RegExp(`^${config.matcher[0]}$`).test(path)).toBe(true);
  });
});
