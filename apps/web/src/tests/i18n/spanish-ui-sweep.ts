/**
 * Barrido antiinglés de la interfaz (`app/(app)`), sobre el código fuente y no sobre el DOM: recorre las
 * páginas, saca cada texto que una persona puede leer o escuchar (nodos de texto JSX, atributos de texto y
 * claves de objeto con texto) y falla si aparece vocabulario inglés conocido.
 *
 * No traduce ni certifica: es un detector. Las citas de contrato, los nombres de archivo y los identificadores
 * no son copia de interfaz, así que se quedan fuera del vocabulario y de la lista de excepciones.
 *
 * El barrido de navegador (`src/tests/english-sweep.ts`) cubre los estados que ya están pintados; este cubre
 * el código de todas las páginas, incluidos los estados que ningún test renderiza.
 */
import fs from "node:fs";
import path from "node:path";

/**
 * Vocabulario inglés de interfaz: palabras que no pintan nada en una pantalla en español. Las ambiguas
 * (no, error, total, normal, actual, real, control, base, final, media, status...) se quedan fuera a
 * propósito, o marcarían español correcto.
 */
export const ENGLISH_WORDS = [
  // estados y verbos de la interfaz
  "loading", "loaded", "load", "save", "saved", "saving", "cancel", "delete", "deleted", "remove", "edit",
  "search", "filter", "filters", "select", "selected", "submit", "close", "closed", "next", "previous",
  "back", "continue", "create", "created", "update", "updated", "refresh", "retry", "reload", "apply",
  "reset", "clear", "view", "show", "hide", "expand", "collapse", "download", "upload", "export", "copy",
  "paste", "share", "print", "help", "support", "settings", "profile", "account", "sign", "login", "logout",
  "password", "username", "owner", "assignee", "priority", "severity", "due", "overdue", "progress",
  "pending", "completed", "failed", "failure", "warning", "success", "invalid", "required", "optional",
  "missing", "empty", "unknown", "none", "average", "summary", "overview", "dashboard", "project",
  "projects", "document", "documents", "alert", "alerts", "review", "evidence", "report", "reports",
  "budget", "schedule", "milestone", "milestones", "changes", "analysis", "analytics", "observability",
  "stakeholders", "stakeholder", "matrix", "template", "templates", "welcome", "hello", "yes", "all", "any",
  "other", "others", "more", "less", "first", "last", "page", "pages", "rows", "columns", "sort",
  "ascending", "descending", "confirm", "dismiss", "skip", "done", "finish", "finished", "ready",
  "preparing", "generating", "analyzing", "computing", "calculating", "waiting", "please", "try",
  "something", "wrong", "unable", "sorry", "thanks", "thank", "home", "detail", "details", "see", "each",
  "every", "both", "either", "neither", "same", "different", "new", "old", "second", "third", "recent",
  "latest", "current", "upcoming", "future", "past", "morning", "afternoon", "evening", "night", "online",
  "offline", "connected", "disconnected", "synced", "sync", "live", "list", "table", "card", "cards",
  "grid", "kanban", "board", "chart", "charts", "graph", "metric", "metrics", "trend", "trends", "value",
  "values", "amount", "cost", "costs", "price", "currency", "quantity", "unit", "units", "percent",
  "percentage", "score", "rate", "ratio", "target", "forecast", "baseline", "variance", "contract",
  "contracts", "clause", "clauses", "party", "parties", "vendor", "vendors", "supplier", "suppliers",
  "buyer", "client", "customer", "team", "teams", "member", "members", "user", "users", "admin", "role",
  "permission", "permissions", "access", "invite", "invitation", "accept", "decline", "approve",
  "approved", "reject", "rejected", "resolve", "resolved", "unresolved", "assign", "unassigned", "archive",
  "archived", "draft", "published", "restore", "duplicate", "rename", "move", "link", "unlink", "attach",
  "attachment", "attachments", "note", "notes", "comment", "comments", "activity", "activities", "event",
  "events", "history", "log", "logs", "audit", "version", "versions", "revision", "revisions", "source",
  "sources", "file", "files", "folder", "folders", "image", "images", "size", "format", "language",
  "theme", "dark", "light", "mode", "sidebar", "header", "footer", "breadcrumb", "banner", "tab", "tabs",
  "dialog", "modal", "tooltip", "badge", "button", "input", "form", "field", "fields", "checkbox",
  "dropdown", "placeholder", "label", "notice", "toast", "spinner", "skeleton", "state", "steps", "step",
  "wizard", "complete", "incomplete", "started", "start", "stop", "pause", "high", "medium",
  "low", "critical", "urgent", "active", "inactive", "enabled", "disabled", "available", "unavailable",
  // Fuera a propósito por ser también español: «has» (haber), «resume» (resumir), «roles», «no», «error»,
  // «total», «normal», «actual», «real», «media», «status».
  // palabras función que solo aparecen en prosa inglesa
  "the", "and", "with", "from", "for", "this", "that", "these", "those", "is", "are", "was", "were",
  "will", "would", "should", "must", "cannot", "could", "might", "have", "had", "your", "you",
  "our", "their", "there", "here", "also", "only", "just", "again", "yet", "still", "already", "soon",
  "later", "now", "today", "yesterday", "tomorrow", "week", "weeks", "month", "months", "year", "years",
  "day", "days", "hour", "hours", "minute", "minutes", "seconds", "never", "always", "sometimes",
  "often", "rarely", "usually", "early", "late", "maybe", "how", "why", "what", "when", "where", "which",
  "who", "because", "before", "after", "between", "without", "within", "through", "about", "into", "per",
  "over", "under", "while", "until", "unless", "however", "therefore", "instead", "according",
];

/** Nombres de producto, normas, siglas y términos que la copia en español usa tal cual. */
export const ALLOW = [
  "WBS", "RACI", "EPC", "PDF", "API", "APIs", "CSV", "XLSX", "XLS", "JSON", "HTTP", "HTTPS", "URL", "UUID",
  "SLA", "KPI", "KPIs", "ADR", "SOTA", "OCR", "IA", "LLM", "N4", "B1", "B10", "B12", "C4", "G2", "G5",
  "C2Pro", "C2PRO", "Demo-EPC-01", "PJ01", "OpenAPI", "Orval", "Supabase", "PostgreSQL", "GitHub",
  "Clerk", "Railway", "Vercel", "Playwright", "Vitest", "Sentry", "Codecov", "SonarCloud", "es-ES",
  "EUR", "USD", "OK", "demo", "Demo", "DEMO",
  // Términos que el producto usa así en español: el score de coherencia conserva su nombre y «kanban» es el
  // préstamo que la interfaz ya usa para la vista de tablero.
  "score", "kanban",
];

/** Atributos y claves de objeto cuyo valor lee una persona. */
const TEXT_KEYS = [
  "placeholder", "title", "aria-label", "aria-description", "aria-placeholder", "alt", "label", "description",
  "heading", "subtitle", "subheading", "message", "text", "summary", "hint", "helperText", "emptyText",
  "emptyMessage", "emptyLabel", "confirmLabel", "cancelLabel", "ctaLabel", "buttonLabel", "tooltip",
  "errorMessage", "successMessage", "caption", "legend", "name", "reason", "detail", "note",
];

const ACCENTED = "áéíóúüñÁÉÍÓÚÜÑ";
const WORD_RE = new RegExp(
  `(?<![\\w${ACCENTED}])(${[...new Set(ENGLISH_WORDS)].sort((a, b) => b.length - a.length).join("|")})(?![\\w${ACCENTED}])`,
  "i",
);
const ALLOW_RE = new RegExp(`\\b(?:${ALLOW.map((a) => a.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})\\b`, "gi");

export type UiString = { text: string; line: number };
export type EnglishHit = { file: string; line: number; text: string; word: string };

function lineOf(source: string, index: number): number {
  let line = 1;
  for (let i = 0; i < index; i += 1) if (source[i] === "\n") line += 1;
  return line;
}

/** Texto con forma de código (una comparación, una ruta, una lista de clases), no copia de interfaz. */
function looksLikeCode(text: string): boolean {
  return /[=;()[\]&|!<>]|=>|:\/\/|\$\{/.test(text);
}

/**
 * Cada texto que una persona lee en un archivo, como {text, line}. Los comentarios se vacían primero para que
 * su prosa inglesa no se confunda con copia de interfaz.
 */
export function extractUiStrings(source: string): UiString[] {
  const code = source
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "))
    .replace(/(^|[^:"'`\\])\/\/[^\n]*/g, (m) => m.replace(/[^\n]/g, " "));

  const found: UiString[] = [];
  const push = (text: string, index: number) => {
    const clean = text.replace(/\s+/g, " ").trim();
    if (clean.length < 2) return;
    if (!/[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]/.test(clean)) return;
    if (looksLikeCode(clean)) return;
    found.push({ text: clean, line: lineOf(code, index) });
  };

  // 1) Nodos de texto JSX: entre el cierre de una etiqueta y la apertura de la siguiente, sin llaves.
  for (const m of code.matchAll(/(?<=>)([^<>{}]+)(?=<)/g)) {
    if (!/[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]/.test(m[1])) continue;
    push(m[1], (m.index ?? 0) + 1);
  }

  // 2) Atributos de texto: attr="texto" y attr={"texto"} / attr={'texto'} / attr={`texto`}.
  const keys = TEXT_KEYS.map((k) => k.replace(/-/g, "\\-")).join("|");
  const attr = new RegExp(
    `(?:${keys})\\s*=\\s*(?:"([^"]*)"|'([^']*)'|\\{\\s*["'\`]([^"'\`]*)["'\`]\\s*\\})`,
    "g",
  );
  for (const m of code.matchAll(attr)) push(m[1] ?? m[2] ?? m[3] ?? "", m.index ?? 0);

  // 3) Claves de objeto con texto y llamadas que pintan un mensaje: label: "...", toast("..."),
  //    friendlyError(err, "...").
  const objKey = new RegExp(`(?:${keys})\\s*:\\s*["'\`]([^"'\`]*)["'\`]`, "g");
  for (const m of code.matchAll(objKey)) push(m[1], m.index ?? 0);
  for (const m of code.matchAll(
    /\b(?:toast|friendlyError|setError|setMessage|setStatus|confirm)\s*\(\s*(?:[^,"'`()]+,\s*)?["'`]([^"'`]*)["'`]/g,
  )) {
    push(m[1], m.index ?? 0);
  }

  return found;
}

/** Aciertos ingleses en los textos de un archivo. Lista vacía = limpio. */
export function englishInSource(file: string, source: string): EnglishHit[] {
  const hits: EnglishHit[] = [];
  for (const { text, line } of extractUiStrings(source)) {
    const stripped = text.replace(ALLOW_RE, " ");
    const m = stripped.match(WORD_RE);
    if (m) hits.push({ file, line, text, word: m[1].toLowerCase() });
  }
  return hits;
}

/** Archivos de página (.tsx/.jsx, sin tests) de un directorio, recursivo. */
export function pageSources(dir: string, out: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "node_modules" || entry.name === ".next") continue;
      pageSources(full, out);
    } else if (/\.(tsx|jsx)$/.test(entry.name) && !/\.(test|spec)\./.test(entry.name)) {
      out.push(full);
    }
  }
  return out;
}

/** Aciertos ingleses bajo las raíces dadas, con la ruta relativa a la raíz de apps/web. */
export function scanPages(webRoot: string, roots: string[] = ["app/(app)"]): EnglishHit[] {
  const hits: EnglishHit[] = [];
  for (const root of roots) {
    const dir = path.resolve(webRoot, root);
    if (!fs.existsSync(dir)) throw new Error(`spanish-ui-sweep: no existe ${dir}`);
    for (const file of pageSources(dir)) {
      const rel = path.relative(webRoot, file);
      hits.push(...englishInSource(rel, fs.readFileSync(file, "utf8")));
    }
  }
  return hits;
}
