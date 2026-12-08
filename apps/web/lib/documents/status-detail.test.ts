import { describe, expect, it } from "vitest";
import { localizeStatusDetail } from "./status-detail";
import { englishFindings } from "@/src/tests/english-sweep";

function english(text: string): string[] {
  const el = document.createElement("p");
  el.textContent = text;
  return englishFindings(el);
}

describe("localizeStatusDetail", () => {
  it("translates the ingestion sentence the founder saw", () => {
    expect(localizeStatusDetail("Document ingestion is still in progress. Analysis has not started."))
      .toBe("La ingesta del documento sigue en curso. El análisis no ha empezado.");
  });

  it("translates every backend sentence, including counts and N4 details", () => {
    const samples = [
      "Upload accepted. Ingestion is queued; analysis has not started.",
      "Document parsing is in progress. Analysis has not started.",
      "Document analysis completed.",
      "Document processing failed before analysis could start.",
      "3 reviews are pending for this document. Open the project review queue to act on them.",
      "Partial N4 findings are available but not approved. Open the proposed findings to see analyzed windows.",
      "AI budget limit reached. Contractual AI analysis is incomplete.",
      "WBS source stored. A WBS source document is never ingested or analysed; create a WBS import to parse it deterministically.",
    ];
    for (const sample of samples) {
      const out = localizeStatusDetail(sample) ?? "";
      expect(out).not.toBe(sample);
      expect(english(out)).toEqual([]);
    }
    expect(localizeStatusDetail("3 reviews are pending for this document. Open the project review queue to act on them."))
      .toContain("Hay 3 revisiones pendientes");
  });

  it("returns null for empty input and keeps unknown text", () => {
    expect(localizeStatusDetail(undefined)).toBeNull();
    expect(localizeStatusDetail("  ")).toBeNull();
    expect(localizeStatusDetail("Texto ya en español")).toBe("Texto ya en español");
  });
});
