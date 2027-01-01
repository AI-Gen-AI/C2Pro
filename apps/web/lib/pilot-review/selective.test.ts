import { describe, expect, it } from "vitest";
import { isSelectiveRun } from "./selective";

describe("isSelectiveRun", () => {
  it("detects B1 runs by decision_scope or final_approval", () => {
    expect(isSelectiveRun({ decision_scope: "PER_FINDING_TRUST_DECISION" })).toBe(true);
    expect(isSelectiveRun({ final_approval: "PER_FINDING" })).toBe(true);
  });
  it("legacy and unknown responses are not selective", () => {
    expect(isSelectiveRun({ decision_scope: "PROVISIONAL_REVIEWER_INTENT", final_approval: "SEPARATE_ACT" })).toBe(false);
    expect(isSelectiveRun({})).toBe(false);
    expect(isSelectiveRun(null)).toBe(false);
    expect(isSelectiveRun(undefined)).toBe(false);
  });
});
