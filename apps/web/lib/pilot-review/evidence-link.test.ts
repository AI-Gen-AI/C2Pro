import { describe, expect, it } from "vitest";
import { evidenceHref, readEvidenceTarget } from "./evidence-link";

describe("evidenceHref", () => {
  it("carries only ids, page and quote index", () => {
    const href = evidenceHref({ projectId: "p 1", documentId: "d1", page: 5, findingId: "f-9", quoteIndex: 1 });
    const url = new URL(href, "http://x");
    expect(url.pathname).toBe("/projects/p%201/evidence");
    expect(url.searchParams.get("documentId")).toBe("d1");
    expect(url.searchParams.get("page")).toBe("5");
    expect(url.searchParams.get("finding")).toBe("f-9");
    expect(url.searchParams.get("q")).toBe("1");
    expect([...url.searchParams.keys()].sort()).toEqual(["documentId", "finding", "page", "q"]);
  });
  it("never puts contract text in the URL", () => {
    const href = evidenceHref({ projectId: "p", findingId: "f", quoteIndex: 0, page: 2 } as never);
    expect(href).not.toMatch(/quote=/);
    expect(decodeURIComponent(href)).not.toMatch(/penalizaciones|responder/i);
  });
  it("omits an invalid page and a quote index without a finding", () => {
    const url = new URL(evidenceHref({ projectId: "p", page: 0, quoteIndex: 2 }), "http://x");
    expect(url.searchParams.has("page")).toBe(false);
    expect(url.searchParams.has("q")).toBe(false);
  });
});

describe("readEvidenceTarget", () => {
  it("round-trips", () => {
    const url = new URL(evidenceHref({ projectId: "p", page: 3, findingId: "f1", quoteIndex: 2 }), "http://x");
    expect(readEvidenceTarget(url.searchParams)).toEqual({
      page: 3, findingId: "f1", quoteIndex: 2, revisionId: null, documentId: null,
    });
  });
  it("is null without a finding and tolerates a bad page or index", () => {
    expect(readEvidenceTarget(new URLSearchParams("page=3"))).toBeNull();
    expect(readEvidenceTarget(new URLSearchParams("finding=x&page=abc&q=zz"))).toEqual({
      page: null, findingId: "x", quoteIndex: -1, revisionId: null, documentId: null,
    });
  });
});

describe("evidence link revision identity", () => {
  it("carries the finding's revision as findingRevision (never the pinned-PDF revisionId) and reads it back", () => {
    const href = evidenceHref({ projectId: "p", documentId: "d1", findingId: "f1", quoteIndex: 0, revisionId: "rev-7" });
    const url = new URL(href, "http://x");
    expect(url.searchParams.get("findingRevision")).toBe("rev-7");
    expect(url.searchParams.has("revisionId")).toBe(false);
    expect(readEvidenceTarget(url.searchParams)).toMatchObject({ revisionId: "rev-7", documentId: "d1" });
  });
});
