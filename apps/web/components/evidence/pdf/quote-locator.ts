/**
 * Finds a quoted passage inside the text items of one PDF page, so the viewer can highlight it.
 *
 * pdf.js splits a page into small text items (words, lines). A quote usually spans several of them and may be
 * hyphenated or re-spaced by the layout, so the match runs over the items joined into one normalised string and
 * is mapped back to the item indices it covers. Matching is literal (after normalisation); if the whole quote is
 * not found, its opening words are tried so a layout difference at the end does not lose the location.
 */
export function normalizeForMatch(value: string): string {
  return value
    .normalize("NFKC")
    .replace(/[‘’‚‛]/g, "'")
    .replace(/[“”„‟]/g, '"')
    .replace(/[­]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();
}

interface Range {
  index: number;
  start: number;
  end: number;
}

/** The indices (into `items`) of the text items that make up the quote; empty when it is not on this page. */
export function locateQuoteItems(items: ReadonlyArray<string | null | undefined>, quote: string): Set<number> {
  const ranges: Range[] = [];
  let joined = "";
  items.forEach((raw, index) => {
    if (typeof raw !== "string") return;
    const text = normalizeForMatch(raw);
    if (!text) return;
    if (joined.endsWith("-") && /^[a-záéíóúüñ]/.test(text)) {
      // A word broken across lines: drop the hyphen and glue the halves.
      joined = joined.slice(0, -1);
    } else if (joined.length > 0) {
      joined += " ";
    }
    const start = joined.length;
    joined += text;
    ranges.push({ index, start, end: joined.length });
  });

  const needle = normalizeForMatch(quote).replace(/-\s+(?=[a-záéíóúüñ])/g, "");
  if (!needle) return new Set();
  const words = needle.split(" ");
  const candidates = [needle, words.slice(0, 12).join(" "), words.slice(0, 6).join(" ")]
    .filter((candidate, i, all) => candidate.length >= 12 && all.indexOf(candidate) === i);

  for (const candidate of candidates) {
    const at = joined.indexOf(candidate);
    if (at === -1) continue;
    const end = at + candidate.length;
    return new Set(ranges.filter((range) => range.start < end && range.end > at).map((range) => range.index));
  }
  return new Set();
}

export function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export const QUOTE_MARK_ATTRIBUTE = "data-quote-highlight";

/** What the text layer shows for one item: the text, wrapped in a highlight when the item is part of the quote. */
export function renderTextItem(str: string, highlighted: boolean): string {
  const safe = escapeHtml(str);
  return highlighted
    ? `<mark ${QUOTE_MARK_ATTRIBUTE}="true" style="background:rgba(250,204,21,0.55);color:transparent;border-radius:2px">${safe}</mark>`
    : safe;
}
