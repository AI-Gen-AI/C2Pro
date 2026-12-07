import { describe, expect, it } from "vitest";
import { evidenceHref, readRequestedQuote } from "./evidence-link";

describe("evidenceHref", () => {
  it("carries document, page and quote", () => {
    const href = evidenceHref({ projectId: "p 1", documentId: "d1", page: 5, quote: "  Las   penalizaciones\nno tienen límite " });
    const url = new URL(href, "http://x");
    expect(url.pathname).toBe("/projects/p%201/evidence");
    expect(url.searchParams.get("documentId")).toBe("d1");
    expect(url.searchParams.get("page")).toBe("5");
    expect(url.searchParams.get("quote")).toBe("Las penalizaciones no tienen límite");
  });
  it("omits an invalid page and clips a very long quote", () => {
    const url = new URL(evidenceHref({ projectId: "p", page: 0, quote: "a".repeat(900) }), "http://x");
    expect(url.searchParams.has("page")).toBe(false);
    expect(url.searchParams.get("quote")).toHaveLength(400);
  });
});

describe("readRequestedQuote", () => {
  it("round-trips", () => {
    const url = new URL(evidenceHref({ projectId: "p", page: 3, quote: "texto citado" }), "http://x");
    expect(readRequestedQuote(url.searchParams)).toEqual({ page: 3, text: "texto citado" });
  });
  it("is null without a quote and ignores a bad page", () => {
    expect(readRequestedQuote(new URLSearchParams("page=3"))).toBeNull();
    expect(readRequestedQuote(new URLSearchParams("quote=x&page=abc"))).toEqual({ page: null, text: "x" });
  });
});
