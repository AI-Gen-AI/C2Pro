import { describe, expect, it } from "vitest";
import { englishFindings } from "./english-sweep";

function html(markup: string): Element {
  const div = document.createElement("div");
  div.innerHTML = markup;
  return div;
}

describe("english sweep helper", () => {
  it("flags English UI text and raw codes", () => {
    expect(englishFindings(html("<p>Loading entities...</p>"))).toHaveLength(1);
    expect(englishFindings(html("<p>The decision could not be saved</p>"))).toHaveLength(1);
    expect(englishFindings(html("<span>PENDING_REVIEW_REQUIRED</span>"))).toHaveLength(1);
    expect(englishFindings(html("<span>No se pudo cargar</span><button>Aprobar</button>"))).toEqual([]);
  });
  it("also flags English in accessible names, tooltips, placeholders and alt text", () => {
    expect(englishFindings(html('<button aria-label="Toggle dark mode">x</button>'))).toHaveLength(1);
    expect(englishFindings(html('<input placeholder="Select status" />'))).toHaveLength(1);
    expect(englishFindings(html('<div title="Edit Budget Item"></div>'))).toHaveLength(1);
    expect(englishFindings(html('<img alt="Loading preview" />'))).toHaveLength(1);
    expect(englishFindings(html('<button aria-label="Menú de usuario" title="Cerrar">x</button><input placeholder="Buscar en el documento" />'))).toEqual([]);
  });
  it("ignores contract quotes and code", () => {
    expect(englishFindings(html("<blockquote>The Contractor shall pay</blockquote><q>This is the clause</q><code>doc_id</code>"))).toEqual([]);
  });
});
