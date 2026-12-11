import { describe, expect, it } from "vitest";
import type { EvidenceTarget } from "./evidence-link";
import type { PilotFinding } from "./findings";
import { resolveRequestedQuote } from "./use-requested-quote";
import type { PilotReport } from "./use-pilot-findings";

const quote = (text: string, page: number | null) => ({
  text, page, pageConfirmed: page !== null, clause: null, status: "VERIFIED_EXACT" as const, spans: [],
});

function finding(overrides: Partial<PilotFinding> = {}): PilotFinding {
  return {
    id: "a1", ordinal: 0, title: "t", summary: "", description: "", severity: "ALTA", type: "RIESGO",
    controlId: "EPC-01", ask: null, quotes: [quote("primera", 4), quote("segunda", 9)], decision: null,
    isGlobalReview: true, documentId: "d1", revisionId: "r1", raw: null, ...overrides,
  };
}

function report(findings: PilotFinding[], revisionId: string | null = "r1"): PilotReport {
  return {
    source: "alerts", row: null, rowId: null, documentId: "d1", documentName: null, createdAt: null, findings,
    coverage: null, revisionId, selective: true, findingCount: findings.length, integrity: "ok",
  };
}

const target = (overrides: Partial<EvidenceTarget> = {}): EvidenceTarget => ({
  page: null, findingId: "a1", quoteIndex: 1, revisionId: "r1", documentId: "d1", ...overrides,
});

describe("resolveRequestedQuote", () => {
  it("resolves the indexed quote with the quote's own page, ignoring the link's page", () => {
    const state = resolveRequestedQuote(report([finding()]), target({ page: 77 }));
    expect(state).toEqual({ quote: expect.objectContaining({ page: 9, text: "segunda" }), unavailable: false });
  });

  it("an index that does not exist is unavailable, never the first quote", () => {
    expect(resolveRequestedQuote(report([finding()]), target({ quoteIndex: 5 }))).toEqual({ quote: null, unavailable: true });
    expect(resolveRequestedQuote(report([finding()]), target({ quoteIndex: -1 })).unavailable).toBe(true);
  });

  it("an unknown finding or no report is unavailable", () => {
    expect(resolveRequestedQuote(report([finding()]), target({ findingId: "zzz" })).unavailable).toBe(true);
    expect(resolveRequestedQuote(null, target()).unavailable).toBe(true);
  });

  it("a different, missing or stale revision is unavailable", () => {
    expect(resolveRequestedQuote(report([finding()]), target({ revisionId: "r0" })).unavailable).toBe(true);
    expect(resolveRequestedQuote(report([finding()]), target({ revisionId: null })).unavailable).toBe(true);
    expect(resolveRequestedQuote(report([finding()], "r2"), target()).unavailable).toBe(true);
  });

  it("a different document is unavailable", () => {
    expect(resolveRequestedQuote(report([finding()]), target({ documentId: "d2" })).unavailable).toBe(true);
  });

  it("legacy findings (no revision) still resolve by id and index", () => {
    const legacy = finding({ revisionId: null, documentId: null });
    expect(resolveRequestedQuote(report([legacy], null), target({ revisionId: null })).quote?.text).toBe("segunda");
  });
});
