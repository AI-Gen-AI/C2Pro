import { describe, expect, it } from "vitest";
import { escapeHtml, locateQuoteItems, renderTextItem } from "./quote-locator";

describe("locateQuoteItems", () => {
  const page = [
    "ARTÍCULO 12 — PENALIZACIONES", // 0
    "Las penalizaciones por", // 1
    "retraso no tendrán límite", // 2
    "alguno y se aplicarán", // 3
    "desde el primer día.", // 4
    "El contratista deberá", // 5
  ];

  it("maps a quote spanning several items to exactly those items", () => {
    const hit = locateQuoteItems(page, "Las penalizaciones por retraso no tendrán límite alguno");
    expect([...hit].sort()).toEqual([1, 2, 3]);
  });

  it("ignores case, extra spaces and typographic quotes", () => {
    const hit = locateQuoteItems(["Dijo «sí»", "y   firmó  el “anexo”."], "y firmó el \"ANEXO\".");
    expect([...hit]).toEqual([1]);
  });

  it("joins words hyphenated across lines", () => {
    const hit = locateQuoteItems(["la responsabi-", "lidad total del contratista"], "la responsabilidad total del contratista");
    expect([...hit].sort()).toEqual([0, 1]);
  });

  it("falls back to the opening words when the end differs", () => {
    const hit = locateQuoteItems(page, "Las penalizaciones por retraso no tendrán límite alguno y además se duplicarán cada mes");
    expect(hit.has(1)).toBe(true);
    expect(hit.has(2)).toBe(true);
  });

  it("returns nothing when the quote is not on the page, or is too short to be safe", () => {
    expect(locateQuoteItems(page, "una frase que no aparece en esta página").size).toBe(0);
    expect(locateQuoteItems(page, "El").size).toBe(0);
    expect(locateQuoteItems([], "cualquier cosa larga aquí").size).toBe(0);
  });

  it("skips non-text items but keeps indices aligned with the page's own item list", () => {
    const hit = locateQuoteItems([null, "texto previo", undefined, "la cita exacta del contrato"], "la cita exacta del contrato");
    expect([...hit]).toEqual([3]);
  });
});

describe("renderTextItem", () => {
  it("wraps highlighted items in a mark and always escapes markup", () => {
    expect(renderTextItem("a <b> & c", false)).toBe("a &lt;b&gt; &amp; c");
    const html = renderTextItem("hola", true);
    expect(html).toContain("<mark data-quote-highlight=\"true\"");
    expect(html).toContain(">hola</mark>");
    expect(escapeHtml("\"'")).toBe("&quot;&#39;");
  });
});
