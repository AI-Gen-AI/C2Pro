/**
 * Language sweep for the pilot screens (Resumen, Alertas, Revisión, Evidencia): every visible text node must be
 * Spanish. Contract quotes, file names and user-entered text are not translated and are skipped
 * (`blockquote`, `q`, `code`, `pre`, `[data-contract-text]`).
 */
const ENGLISH_WORDS = [
  "the", "and", "of", "is", "are", "was", "were", "this", "that", "with", "from", "could", "please", "again",
  "failed", "failure", "loading", "pending", "approve", "approved", "reject", "rejected", "cancel", "confirm",
  "view", "hide", "show", "evidence", "severity", "status", "entities", "entity", "graph", "relationship",
  "extracted", "yet", "available", "unavailable", "found", "found", "your", "you", "nothing", "changed",
  "saved", "saving", "retry", "refresh", "download", "upload", "search", "filter", "filters", "select",
  "revision", "review", "alerts", "alert", "page", "source", "inspection", "only", "not", "measured",
  "high", "medium", "low", "critical", "unknown", "none", "details", "detail", "technical", "connection",
  "refused", "invalid", "unauthorized", "forbidden", "timeout", "server", "request", "response",
];
const ENGLISH = new RegExp(`\\b(?:${[...new Set(ENGLISH_WORDS)].join("|")})\\b`, "i");
// A raw enum / error code: UPPER_SNAKE or lower_snake with an underscore, shown as text.
const RAW_CODE = /\b[A-Z]{2,}(?:_[A-Z0-9]+)+\b|\b[a-z]{3,}(?:_[a-z0-9]+)+\b/;
const SKIP = "blockquote, q, code, pre, script, style, [data-contract-text]";

export function visibleTextNodes(root: Element): string[] {
  const out: string[] = [];
  const walker = root.ownerDocument.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.textContent?.replace(/\s+/g, " ").trim() ?? "";
    if (!text) continue;
    if (node.parentElement?.closest(SKIP)) continue;
    out.push(text);
  }
  return out;
}

/** Text nodes that look English (stop-word list) or expose a raw enum/code. Empty array = clean. */
export function englishFindings(root: Element): string[] {
  return visibleTextNodes(root).filter((text) => ENGLISH.test(text) || RAW_CODE.test(text));
}
