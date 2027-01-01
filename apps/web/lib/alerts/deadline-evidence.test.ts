/** Test Suite ID: JV1-DEADLINE-ALERTS-API */
import { describe, expect, it } from "vitest";
import { resolveDeadlineQuote } from "./deadline-evidence";
import type { ContractDeadlineResponse } from "./deadlines-api";

const row: ContractDeadlineResponse = {
  id: "deadline-id",
  alert_id: "alert-id",
  title: "A",
  due_date: null,
  unresolved_reason: "relative_to_event",
  days_remaining: null,
  as_of: "2026-12-20",
  severity: null,
  status: "unconfirmed",
  display_status: "unvalidated",
  forecast_status: null,
  evidence: {
    document_id: "contract-id",
    revision_id: "revision-a",
    clause_id: "clause-id",
    page: 12,
    page_end: 13,
    quote: "Delivery is due thirty days after commencement.",
  },
};
const target = {
  deadlineId: row.id,
  documentId: "contract-id",
  revisionId: "revision-a",
  clauseId: "clause-id",
};

describe("deadline evidence provenance", () => {
  it("uses only the literal quote and physical page from the matching deadline row", () => {
    expect(resolveDeadlineQuote([row], target)).toEqual({
      page: 12,
      text: row.evidence.quote,
    });
  });
  it.each([
    { deadlineId: "another" },
    { documentId: "another" },
    { revisionId: "current" },
    { clauseId: "another" },
  ])("does not resolve a mismatched source %o", (wrong) => {
    expect(resolveDeadlineQuote([row], { ...target, ...wrong })).toBeNull();
  });
  it("does not infer a page or substitute a different row when evidence is absent", () => {
    expect(resolveDeadlineQuote([], target)).toBeNull();
    expect(
      resolveDeadlineQuote(
        [{ ...row, evidence: { ...row.evidence, page: 0 } }],
        target,
      ),
    ).toBeNull();
  });
});
