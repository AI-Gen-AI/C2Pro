/**
 * JV1-F1 — pilot review surface: Resumen, Alertas, Revisión, Evidencia, against the B1 wire shape (ADR-034).
 *
 * The API is mocked at the network layer (page.route), so the spec needs the web app and the authenticated `chromium`
 * project (Clerk storage state) but no backend. Covered: `selective_reviews` as the only source of the 20 controls,
 * 38 findings and the zero-findings run (the HITL queue must not be read for either), the evidence link carrying ids
 * and the revision, a stale revision showing "Cita no disponible para esta versión del documento", real Alertas
 * content (Propuesta por IA, Confirmar / No procede with a reason, filters) and a per-finding Revisión without the
 * whole-analysis approval, and an English sweep over text and attributes on every screen.
 *
 * CI: this file is run by the `frontend-e2e-smoke` job only when that job lists it (see the PR comment). The DTO
 * cases run unconditionally in `src/tests/pilot-review-chain.test.tsx`.
 */
import { randomBytes } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import {
  B1_DOC, B1_DOC_2, B1_OLD_REVISION, B1_PAGE_COUNT, B1_PROJECT as PROJECT, B1_QUOTE as QUOTE, B1_QUOTE_PAGE as QUOTE_PAGE,
  B1_REVISION, B1_ROW, b1AutoAccepted, b1List, b1ListTwoDocuments, coverageRows, hitlFindingsView, hitlQueueItem,
} from "../fixtures/b1-contract";

// Visible English that must not appear on the four screens (the unit sweep in src/tests/english-sweep.ts is wider).
const ENGLISH = [
  /\bPending\b/, /\bSeverity\b/, /\bConfidence\b/, /\bSLA\b/, /\bHITL\b/, /\bNo alerts\b/,
  /\bApprove\b/, /\bReject\b/, /Relationship Graph/, /Extracted Entities/, /\bView evidence\b/,
  /\bLoading\b/, /\bFailed\b/, /\bTry again\b/, /\bNot measured\b/, /\bInspection only\b/,
  /\bThe\b.*\bcould not\b/i, /\b(?:active|draft)\b/, /\bToggle\b/, /\bNotifications?\b/, /\bSign out\b/,
];
const ENGLISH_ATTRIBUTE = /\b(?:Toggle|Notifications?|User menu|Breadcrumb|Select|Search|Filter|Close|Open|Loading)\b/;

let queueReads = 0;

// The browser calls `/api/<resource>`: `normalizeGeneratedApiUrl` (lib/api/client.ts) strips the generated
// `/api/v1` prefix and applies the `/api` base URL once, and the Next proxy adds `/v1` server-side. A glob on
// `/api/v1/...` therefore never matches (the first CI run proved it), so the mocks match both spellings.
const API = String.raw`/api(?:/v1)?`;
const route = (path: string) => new RegExp(`${API}${path}(?:\\?.*)?$`);

/** A real, minimal PDF: `pages` pages of text, with the contract quote on `QUOTE_PAGE` (WinAnsi, so á is \\341). */
function buildPdf(pages = B1_PAGE_COUNT): Buffer {
  const winAnsi = (text: string) => text.replace(/á/g, "\\341").replace(/é/g, "\\351").replace(/í/g, "\\355")
    .replace(/ó/g, "\\363").replace(/ú/g, "\\372").replace(/ñ/g, "\\361");
  const objects: string[] = ["<< /Type /Catalog /Pages 2 0 R >>", ""];
  const kids: number[] = [];
  const fontId = 3 + pages * 2;
  for (let i = 1; i <= pages; i += 1) {
    const pageId = 3 + (i - 1) * 2;
    const text = i === QUOTE_PAGE ? QUOTE : `Pagina ${i} del contrato`;
    const stream = `BT /F1 12 Tf 40 700 Td (${winAnsi(text)}) Tj ET`;
    objects[pageId - 1] = `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 ${fontId} 0 R >> >> /Contents ${pageId + 1} 0 R >>`;
    objects[pageId] = `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`;
    kids.push(pageId);
  }
  objects[1] = `<< /Type /Pages /Kids [${kids.map((id) => `${id} 0 R`).join(" ")}] /Count ${pages} >>`;
  objects[fontId - 1] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>";
  let body = "%PDF-1.4\n";
  const offsets: number[] = [];
  objects.forEach((object, index) => {
    offsets.push(Buffer.byteLength(body, "latin1"));
    body += `${index + 1} 0 obj\n${object}\nendobj\n`;
  });
  const xref = Buffer.byteLength(body, "latin1");
  body += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  for (const offset of offsets) body += `${String(offset).padStart(10, "0")} 00000 n \n`;
  body += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`;
  return Buffer.from(body, "latin1");
}

/**
 * A scanned-contract stand-in generated in memory (never committed): `pages` image-only pages, each one a raw
 * `side`x`side` 8-bit grey bitmap of random bytes (incompressible, like a scan), ~37 MB for the C1 shape (74 pages).
 */
function buildScannedPdf(pages = 74, side = 700): Buffer {
  const chunks: Buffer[] = [];
  const offsets: number[] = [];
  let length = 0;
  const push = (data: string | Buffer) => {
    const buffer = typeof data === "string" ? Buffer.from(data, "latin1") : data;
    chunks.push(buffer);
    length += buffer.length;
  };
  const object = (id: number, body: string | Buffer[]) => {
    offsets[id] = length;
    push(`${id} 0 obj\n`);
    if (typeof body === "string") push(body);
    else body.forEach((part) => push(part));
    push("\nendobj\n");
  };
  push("%PDF-1.4\n");
  const kids = Array.from({ length: pages }, (_, i) => 3 + i * 3);
  object(1, "<< /Type /Catalog /Pages 2 0 R >>");
  object(2, `<< /Type /Pages /Kids [${kids.map((id) => `${id} 0 R`).join(" ")}] /Count ${pages} >>`);
  for (let i = 0; i < pages; i += 1) {
    const pageId = 3 + i * 3;
    const imageId = pageId + 1;
    const contentId = pageId + 2;
    const content = `q 612 0 0 792 0 0 cm /Im0 Do Q`;
    object(pageId, `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /XObject << /Im0 ${imageId} 0 R >> >> /Contents ${contentId} 0 R >>`);
    object(imageId, [
      Buffer.from(`<< /Type /XObject /Subtype /Image /Width ${side} /Height ${side} /ColorSpace /DeviceGray /BitsPerComponent 8 /Length ${side * side} >>\nstream\n`, "latin1"),
      randomBytes(side * side),
      Buffer.from("\nendstream", "latin1"),
    ]);
    object(contentId, `<< /Length ${content.length} >>\nstream\n${content}\nendstream`);
  }
  const count = 3 + pages * 3;
  const xref = length;
  push(`xref\n0 ${count}\n0000000000 65535 f \n`);
  for (let id = 1; id < count; id += 1) push(`${String(offsets[id]).padStart(10, "0")} 00000 n \n`);
  push(`trailer\n<< /Size ${count} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`);
  return Buffer.concat(chunks);
}

async function mockApi(page: Page, list: unknown, options: { selectiveReview?: boolean } = {}) {
  queueReads = 0;
  await page.route(route(`/alerts/projects/${PROJECT}`), (r) => r.fulfill({ json: list }));
  await page.route(route("/hitl/queue"), (r) => {
    queueReads += 1;
    return r.fulfill({
      json: options.selectiveReview ? { total: 1, items: [hitlQueueItem()] } : { total: 0, items: [] },
    });
  });
  // Contract-only exposure index: validated + projected, unknown for dimensions without evaluated controls.
  await page.route(route(`/coherence/dashboard/${PROJECT}`), (r) => r.fulfill({ json: {
    project_id: PROJECT, tenant_id: "tenant-1", global_score: null, coherence_score: null,
    sub_scores: { SCOPE: null, BUDGET: null, TIME: null, TECHNICAL: null, LEGAL: null, QUALITY: null },
    weights_used: {}, alert_count: 0, document_count: 2, evaluation_is_stale: false,
    score_reason: "triad_incomplete", last_updated: "2026-12-08T10:00:00Z",
    exposure: {
      validated: 35.8, projected: 50.1, pending_reason: null,
      unscored_pending_count: 2, coverage_incomplete: true, unexamined_pages: 4,
      sub_scores: [
        { dimension: "SCOPE", validated: null, projected: null, pending_reason: "INSUFFICIENT_EVIDENCE" },
        { dimension: "BUDGET", validated: 27.5, projected: 38.7, pending_reason: null },
        { dimension: "TIME", validated: 11.3, projected: 11.3, pending_reason: null },
        { dimension: "TECHNICAL", validated: null, projected: null, pending_reason: "INSUFFICIENT_EVIDENCE" },
        { dimension: "LEGAL", validated: 49.9, projected: 66.6, pending_reason: null },
        { dimension: "QUALITY", validated: null, projected: 9.5, pending_reason: "PENDING_APPROVAL" },
      ],
    },
  } }));
  // The documents of the project (the evidence page only opens a document the project lists) and their PDF.
  await page.route(route(`/projects/${PROJECT}/documents`), (r) => r.fulfill({
    json: {
      items: [B1_DOC, B1_DOC_2].map((id, index) => ({
        id, filename: index === 0 ? "contrato-epc.pdf" : "anexo-tecnico.pdf", document_type: "contract",
        status: "completed", status_detail: "", lifecycle_status: "analyzed", retryable: false,
        uploaded_at: "2026-12-08T09:00:00Z", file_size_bytes: 1024,
      })),
      total_count: 2, skip: 0, limit: 100,
    },
  }));
  await page.route(new RegExp(`${API}/documents/[^/]+/download`), (r) =>
    r.fulfill({ status: 200, contentType: "application/pdf", body: buildPdf() }));
  if (options.selectiveReview) {
    await page.route(route(`/hitl/reviews/${B1_ROW}/findings`), (r) => r.fulfill({ json: hitlFindingsView() }));
  }
}

async function expectNoEnglish(page: Page) {
  const text = await page.locator("main").innerText();
  for (const pattern of ENGLISH) expect(text, `English string ${pattern}`).not.toMatch(pattern);
  const attributes = await page.locator("body").evaluate((body) =>
    Array.from(body.querySelectorAll("[aria-label], [title], [placeholder], [alt]")).flatMap((element) =>
      ["aria-label", "title", "placeholder", "alt"].flatMap((name) => element.getAttribute(name) ?? [])));
  for (const value of attributes) expect(value, `English attribute "${value}"`).not.toMatch(ENGLISH_ATTRIBUTE);
}

test.describe("JV1-F1 pilot review surface (B1 shapes)", () => {
  test("Resumen: KPI strip, top 5 as a risk register and the controls as one summary line", async ({ page }) => {
    await mockApi(page, b1List(38, coverageRows({ "EPC-01": "CON_RIESGO", "EPC-02": "CUBIERTO", "EPC-03": "AUSENTE" })));
    await page.goto(`/projects/${PROJECT}`);
    await expect(page.getByTestId("ai-notice").first()).toContainText("C2Pro usa IA y puede cometer errores");
    // F5: no legacy dashboard on a B1 Resumen, one compact documents line instead.
    await expect(page.getByTestId("overview-documents-line")).toContainText("Documentos: contrato listo");
    await expect(page.getByText("Indicadores del proyecto")).toHaveCount(0);
    await expect(page.getByText("Alertas recientes")).toHaveCount(0);
    // Exposure comes back for B1 (contract only); Coherence stays a separate, unavailable signal.
    await expect(page.getByTestId("exposure-explainer")).toContainText("no representa un importe económico ni una probabilidad");
    await expect(page.getByTestId("exposure-validated-help")).toContainText("riesgos ya aceptados o confirmados");
    await expect(page.getByRole("region", { name: "Exposición del proyecto" })).toBeVisible();
    await expect(page.getByTestId("exposure-validated")).toHaveText("35.8");
    await expect(page.getByTestId("exposure-projected")).toHaveText("50.1");
    await expect(page.getByTestId("exposure-dimension-BUDGET")).toContainText("Presupuesto");
    await expect(page.getByTestId("exposure-dimension-SCOPE")).toContainText("Sin hallazgos en esta área");
    await expect(page.getByTestId("exposure-unscored")).toContainText("2 hallazgos pendientes sin gravedad: no incluidos en la proyección.");
    await expect(page.getByTestId("exposure-coverage-incomplete")).toContainText("la exposición puede estar infravalorada.");
    await expect(page.getByTestId("report-count-CRITICA")).toContainText("Críticos");
    await expect(page.getByTestId("report-decisions")).toContainText("Pendientes de tu decisión");
    const top = page.getByRole("region", { name: /Riesgos prioritarios para negociar/i });
    const rows = top.locator('tbody tr[data-testid^="risk-row-"]');
    await expect(rows).toHaveCount(5);
    await expect(top.getByRole("columnheader")).toHaveText(["Gravedad", "Tipo", "Control EPC", "Riesgo", "Pág.", "Estado", "Acciones"]);
    await expect(rows.first()).toContainText("Hallazgo número 0");
    await expect(rows.first()).toContainText("Requiere tu decisión");
    // What to ask and the literal quote are separate panels, opened on demand.
    await top.getByRole("button", { name: "Qué pedir: Hallazgo número 0" }).click();
    await expect(top.getByTestId("risk-ask-alert-0")).toContainText("Pedir cambio 0");
    await top.getByRole("button", { name: "Cita: Hallazgo número 0" }).click();
    await expect(top.getByTestId("risk-quotes-alert-0")).toContainText(QUOTE);
    await expect(top.getByTestId("risk-ask-alert-0")).not.toContainText(QUOTE);
    await expect(page.getByTestId("report-all-link")).toContainText("Ver todos los hallazgos (38)");
    await expect(page.getByTestId("report-controls")).toHaveCount(0);
    await expect(page.getByTestId("report-controls-summary"))
      .toContainText("20 controles: 1 con riesgo · 1 ausentes · 1 tratados · 17 sin conclusión");
    expect(queueReads, "a B1 run never reads the HITL queue").toBe(0);
    await expectNoEnglish(page);
  });

  test("Resumen P5: downloads the PDF of the selected revision and says why a report is not available", async ({ page }) => {
    await mockApi(page, b1List(5));
    const requests: string[] = [];
    let unavailable = false;
    await page.route(route(`/projects/${PROJECT}/reports/review\\.(?:pdf|docx)`), (r) => {
      requests.push(r.request().url());
      if (unavailable) return r.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ detail: "Selected review not available" }) });
      return r.fulfill({ status: 200, contentType: "application/pdf", body: buildPdf(2) });
    });
    await page.goto(`/projects/${PROJECT}`);

    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Descargar informe (PDF)" }).click(),
    ]);
    expect(download.suggestedFilename()).toBe(`informe-revision-${B1_REVISION}.pdf`);
    expect(requests).toHaveLength(1);
    const query = new URL(requests[0]).searchParams;
    expect(query.get("document_id")).toBe(B1_DOC);
    expect(query.get("document_revision_id")).toBe(B1_REVISION);
    await expect(page.getByTestId("report-export-error")).toHaveCount(0);

    unavailable = true;
    await page.getByRole("button", { name: "Descargar informe (Word)" }).click();
    await expect(page.getByTestId("report-export-error")).toHaveText("Informe no disponible: resultados incompletos");
    await expectNoEnglish(page);
  });

  test("Resumen: a completed analysis with zero findings still shows the controls summary and Sin hallazgos", async ({ page }) => {
    await mockApi(page, b1List(0, coverageRows({ "EPC-05": "AUSENTE" })));
    await page.goto(`/projects/${PROJECT}`);
    await expect(page.getByTestId("report-no-findings")).toContainText("Análisis completado sin hallazgos propuestos");
    await expect(page.getByTestId("report-partial-coverage")).toHaveCount(0);
    await expect(page.getByTestId("report-controls-summary"))
      .toContainText("20 controles: 0 con riesgo · 1 ausentes · 0 tratados · 19 sin conclusión");
    expect(queueReads).toBe(0);
    await expectNoEnglish(page);
  });

  test("Resumen: zero findings with UNKNOWN coverage never implies a completed analysis", async ({ page }) => {
    const list = b1List(0, coverageRows({ "EPC-05": "AUSENTE" }));
    list.selective_reviews[0] = {
      ...list.selective_reviews[0],
      coverage_status: "UNKNOWN",
      section_coverage: undefined,
    };
    await mockApi(page, list);
    await page.goto(`/projects/${PROJECT}`);
    const warning = page.getByTestId("report-partial-coverage");
    await expect(warning).toBeVisible();
    await expect(warning).toContainText("Cobertura no acreditada");
    await expect(warning).toContainText("Revisión manual pendiente");
    const noFindings = page.getByTestId("report-no-findings");
    await expect(noFindings).toContainText("la cobertura no está acreditada");
    await expect(noFindings).not.toContainText("Análisis completado sin hallazgos propuestos");
    await expect(page.getByTestId("report-controls-summary")).toBeVisible();
    expect(queueReads).toBe(0);
    await expectNoEnglish(page);
  });

  test("Resumen: two documents open on the latest selective run and the selector switches document", async ({ page }) => {
    const data = b1ListTwoDocuments(3, 2);
    data.items.forEach((item) => {
      if (item.alert_metadata.document_id === B1_DOC_2) item.created_at = "2026-12-12T10:00:00Z";
    });
    await mockApi(page, data);
    await page.goto(`/projects/${PROJECT}`);
    await expect(page.getByTestId("document-choice-required")).toHaveCount(0);
    await expect(page.getByLabel("Documento de la revisión")).toHaveValue(B1_DOC_2);
    await expect(page.getByTestId("report-all-link")).toContainText("Ver todos los hallazgos (2)");
    await expect(page.getByTestId("report-controls-summary")).toContainText("1 ausentes");
    await page.getByLabel("Documento de la revisión").selectOption(B1_DOC);
    await expect(page.getByTestId("report-all-link")).toContainText("Ver todos los hallazgos (3)");
    await expect(page.getByTestId("report-controls-summary")).toContainText("1 con riesgo");
    await expectNoEnglish(page);
  });

  test("Evidencia: the link carries ids and the revision, never the quote, and highlights it", async ({ page }) => {
    await mockApi(page, b1List(38));
    await page.goto(`/projects/${PROJECT}`);
    await page.getByRole("link", { name: "Ver en el PDF: Hallazgo número 0" }).click();
    await expect(page).toHaveURL(new RegExp(`page=${QUOTE_PAGE}`));
    expect(page.url()).toContain("finding=alert-0");
    expect(page.url()).toContain(`findingRevision=${B1_REVISION}`);
    expect(decodeURIComponent(page.url())).not.toContain(QUOTE);
    await expect(page.locator("mark[data-quote-highlight]").first()).toBeVisible({ timeout: 30_000 });
    await expectNoEnglish(page);
  });

  test("Evidencia: only the PDF and «Citas de este documento»; a quote jumps to its page and highlights it", async ({ page }) => {
    await mockApi(page, b1List(5));
    await page.goto(`/projects/${PROJECT}/evidence?documentId=${B1_DOC}`);
    await expect(page.getByTestId("evidence-pilot-header"))
      .toContainText("Comprueba en el contrato original cada cita en la que se basa un riesgo.");
    await expect(page.getByTestId("document-quotes")).toContainText("Citas de este documento (5)");
    for (const hidden of ["Datos extraídos", "Mapa de relaciones", "Vista 3D", "Explicación de relaciones (IA)"]) {
      await expect(page.getByText(hidden)).toHaveCount(0);
    }
    await page.getByTestId("document-finding-alert-0").click();
    await expect(page).toHaveURL(new RegExp(`page=${QUOTE_PAGE}`));
    expect(page.url()).toContain("finding=alert-0");
    await expect(page.locator("mark[data-quote-highlight]").first()).toBeVisible({ timeout: 30_000 });
    await expectNoEnglish(page);
  });

  test("Evidencia: a link from another document version says the quote is not available and highlights nothing", async ({ page }) => {
    await mockApi(page, b1List(38));
    await page.goto(
      `/projects/${PROJECT}/evidence?documentId=${B1_DOC}&page=${QUOTE_PAGE}&finding=alert-0&q=0&findingRevision=${B1_OLD_REVISION}`,
    );
    await expect(page.getByTestId("evidence-quote-unavailable"))
      .toContainText("Cita no disponible para esta versión del documento");
    await expect(page.locator("mark[data-quote-highlight]")).toHaveCount(0);
    await expectNoEnglish(page);
  });

  test("Alertas: the full register, the Controles EPC facet filters it, and No procede asks for a reason", async ({ page }) => {
    await mockApi(page, b1List(5, coverageRows({ "EPC-02": "AUSENTE", "EPC-03": "CUBIERTO", "EPC-04": "CON_RIESGO" })));
    await page.goto(`/projects/${PROJECT}/alerts`);
    const rows = page.locator('tbody tr[data-testid^="risk-row-"]');
    await expect(rows).toHaveCount(5);
    const facet = page.getByTestId("controls-facet");
    await expect(facet.locator("li")).toHaveCount(20);
    await expect(page.getByTestId("facet-state-EPC-02")).toContainText("Ausente en el contrato");
    await expect(page.getByTestId("facet-state-EPC-03")).toContainText("Tratado sin riesgos detectados");
    await expect(page.getByTestId("facet-state-EPC-01")).toContainText("Sin conclusión del análisis");
    await expect(page.getByTestId("facet-state-EPC-01"))
      .toHaveAttribute("title", "La IA no ha podido concluir sobre este control; revísalo tú.");
    await page.getByTestId("facet-control-EPC-02").click();
    await expect(rows).toHaveCount(1);
    await expect(rows.first()).toContainText("Hallazgo número 1");
    await page.getByRole("button", { name: "Limpiar filtros" }).click();
    await expect(rows).toHaveCount(5);
    await page.getByTestId("risk-chip-CRITICA").click();
    await expect(rows).toHaveCount(2);
    await page.getByRole("button", { name: "Limpiar filtros" }).click();
    await page.getByRole("button", { name: "No procede: Hallazgo número 1" }).click();
    await page.getByTestId("risk-dismiss-submit-alert-1").click();
    await expect(page.getByTestId("risk-error-alert-1")).toContainText("Escribe el motivo");
    await expectNoEnglish(page);
  });

  test("Revisión: B1 runs decide finding by finding in the register (tabs, no whole-analysis approval)", async ({ page }) => {
    await mockApi(page, b1List(5), { selectiveReview: true });
    await page.goto(`/projects/${PROJECT}/review`);
    await expect(page.getByTestId("selective-review-help")).toContainText("Solo los críticos, las discrepancias");
    await expect(page.getByRole("tab", { name: "Requieren tu decisión (3)" })).toHaveAttribute("aria-selected", "true");
    const rows = page.locator('tbody tr[data-testid^="risk-row-"]');
    await expect(rows).toHaveCount(3);
    await expect(rows.first()).toContainText("Requiere tu decisión");
    await page.getByRole("tab", { name: "Todos (5)" }).click();
    await expect(rows).toHaveCount(5);
    await expect(page.getByTestId("approve-item-1")).toHaveCount(0);
    await expect(page.getByTestId("reject-item-1")).toHaveCount(0);
    await expect(page.getByTestId("review-per-finding-item-1")).toHaveCount(0);
    await expectNoEnglish(page);
  });

  test("Resultados parciales: banner, secciones sin revisar y registro de solo lectura", async ({ page }) => {
    await mockApi(page, b1List(0));
    const finding = (i: number, severity: string, exact: boolean) => ({
      finding_key: `partial-${i}`, window_ordinal: 0, title: `Riesgo parcial ${i}`,
      interpretation: `Análisis de la IA ${i}. Más contexto.`, clause_ref: "2.5",
      source_quote: exact ? QUOTE : "Candidato", n2_quote_status: exact ? "N2_EXACT_MATCH" : "NOT_LOCATED",
      severity: "UNASSESSED", severity_status: "PROPOSED_UNVALIDATED", severity_proposed: severity,
      page_start: exact ? QUOTE_PAGE : null, page_end: exact ? QUOTE_PAGE : null,
      page_status: exact ? "PAGE_LOCATED" : "PAGE_UNRESOLVED", original_pdf_quote_status: "UNVERIFIED",
    });
    await page.route(route(`/projects/${PROJECT}/documents/${B1_DOC}/n4-findings`), (r) => r.fulfill({
      json: {
        status: "PARTIAL_UNASSESSED", run_id: "00000000-0000-4000-8000-000000000001",
        document_revision_id: "00000000-0000-4000-8000-000000000002", total_findings: 2,
        coverage: {
          total: 3, windows_with_result: 2, examined: 2, blocked: 1,
          windows: [
            { ordinal: 0, status: "EXAMINED", blocked_reason: null, unresolved_refs: [], has_result: true },
            { ordinal: 1, status: "EXAMINED", blocked_reason: null, unresolved_refs: [], has_result: true },
            { ordinal: 2, status: "BLOCKED", blocked_reason: "MODEL_DID_NOT_EXAMINE_WINDOW", unresolved_refs: [], has_result: false },
          ],
        },
        findings: [finding(0, "CRITICAL", true), finding(1, "LOW", false)],
      },
    }));
    await page.goto(`/projects/${PROJECT}/documents/${B1_DOC}/n4-findings`);
    await expect(page.getByTestId("n4-banner")).toContainText("Análisis incompleto: la IA no revisó todas las secciones");
    await expect(page.getByTestId("n4-banner")).toContainText("no se han guardado como alertas");
    await expect(page.getByTestId("n4-unresolved")).toContainText("Sección 3 de 3");
    const rows = page.locator('tbody tr[data-testid^="risk-row-"]');
    await expect(rows).toHaveCount(2);
    await expect(rows.first()).toContainText("Riesgo parcial 0");
    await page.getByRole("button", { name: "Cita: Riesgo parcial 0" }).click();
    await expect(page.getByTestId("risk-quotes-partial-0")).toContainText("Cita encontrada en el texto · página por confirmar");
    await expect(page.getByRole("button", { name: /^Confirmar|^No procede/ })).toHaveCount(0);
    await expectNoEnglish(page);
  });

  /** ADR-034 Enmienda 1: 6 findings, 0..1 gated, 2..4 accepted by C2Pro, 5 accepted by C2Pro and confirmed by the buyer. */
  function autoAcceptedList() {
    const data = b1List(6, coverageRows({ "EPC-01": "CON_RIESGO" }));
    data.items = [
      ...data.items.slice(0, 2), ...[2, 3, 4].map((i) => b1AutoAccepted(i)), b1AutoAccepted(5, "HUMAN"),
    ] as typeof data.items;
    data.selective_reviews[0].counts = { confirmed_human: 1, accepted_auto: 3, dismissed: 0, pending_decision: 2 };
    return data;
  }
  const NOTICE = "C2Pro usa IA y puede cometer errores: comprueba las citas antes de decidir.";

  test("Enmienda 1: every screen shows the AI notice and Resumen separates the four counts", async ({ page }) => {
    await mockApi(page, autoAcceptedList(), { selectiveReview: true });
    await page.goto(`/projects/${PROJECT}`);
    await expect(page.getByTestId("ai-notice")).toHaveText(NOTICE);
    await expect(page.getByTestId("report-decision-line"))
      .toHaveText("1 confirmados por ti · 3 aceptados por C2Pro · 0 no proceden · 2 pendientes de tu decisión");
    await expect(page.getByTestId("report-auto-accepted")).toContainText("Aceptados por C2Pro");
    for (const path of ["alerts", "review", `evidence?documentId=${B1_DOC}`]) {
      await page.goto(`/projects/${PROJECT}/${path}`);
      await expect(page.getByTestId("ai-notice").first(), path).toHaveText(NOTICE);
    }
    await expectNoEnglish(page);
  });

  test("Enmienda 1: a 33-finding run (17 accepted by C2Pro, 16 gated) shows the server counts and complete coverage", async ({ page }) => {
    const data = b1List(33, coverageRows({ "EPC-01": "CON_RIESGO" }));
    data.items = [
      ...data.items.slice(0, 16), ...Array.from({ length: 17 }, (_, n) => b1AutoAccepted(16 + n)),
    ] as typeof data.items;
    data.selective_reviews[0].counts = { confirmed_human: 0, accepted_auto: 17, dismissed: 0, pending_decision: 16 };
    await mockApi(page, data, { selectiveReview: true });
    await page.goto(`/projects/${PROJECT}`);
    await expect(page.getByTestId("report-auto-accepted")).toContainText("17");
    await expect(page.getByTestId("report-auto-accepted")).toContainText("Aceptados por C2Pro");
    await expect(page.getByTestId("report-decisions")).toContainText("16");
    await expect(page.getByTestId("report-decision-line"))
      .toHaveText("0 confirmados por ti · 17 aceptados por C2Pro · 0 no proceden · 16 pendientes de tu decisión");
    await expect(page.getByTestId("report-legacy-coverage")).toHaveCount(0);
    await expect(page.getByTestId("report-partial-coverage")).toHaveCount(0);
    await expect(page.getByTestId("report-integrity")).toHaveCount(0);
    await expectNoEnglish(page);
  });

  test("Enmienda 1: Alertas shows «Aceptado por C2Pro», filters by it and the buyer can override it", async ({ page }) => {
    let state = autoAcceptedList();
    await mockApi(page, state);
    await page.route(route(`/alerts/projects/${PROJECT}`), (r) => r.fulfill({ json: state }));
    const reviews: Array<{ id: string; body: { decision: string; comment: string } }> = [];
    await page.route(route("/alerts/[^/]+/review"), (r) => {
      const id = r.request().url().match(/alerts\/([^/]+)\/review/)?.[1] ?? "";
      const body = r.request().postDataJSON();
      reviews.push({ id, body });
      state = {
        ...state,
        items: state.items.map((item) => item.id !== id ? item : body.decision === "approve"
          ? { ...item, acceptance_source: "HUMAN" }
          : { ...item, approval_status: "REJECTED", status: "dismissed", acceptance_source: undefined }),
      } as typeof state;
      return r.fulfill({ json: state.items.find((item) => item.id === id) });
    });
    await page.goto(`/projects/${PROJECT}/alerts`);
    const status = (id: string) => page.getByTestId(`risk-status-${id}`);
    await expect(status("alert-3")).toContainText("Aceptado por C2Pro");
    await expect(status("alert-5")).toContainText("Confirmado");
    await page.getByLabel("Estado").selectOption("AUTO_ACCEPTED");
    await expect(page.locator('tbody tr[data-testid^="risk-row-"]')).toHaveCount(3);
    await page.getByRole("button", { name: "Limpiar filtros" }).click();

    await page.getByRole("button", { name: "Confirmar: Hallazgo número 2" }).click();
    await expect.poll(() => reviews.length).toBe(1);
    expect(reviews[0]).toEqual({ id: "alert-2", body: { decision: "approve", comment: "" } });
    await expect(status("alert-2")).toContainText("Confirmado");

    await page.getByRole("button", { name: "No procede: Hallazgo número 3" }).click();
    await page.getByTestId("risk-dismiss-submit-alert-3").click();
    await expect(page.getByTestId("risk-error-alert-3")).toContainText("Escribe el motivo");
    await page.getByLabel(/Motivo/).fill("La cláusula no aplica a este alcance");
    await page.getByTestId("risk-dismiss-submit-alert-3").click();
    await expect.poll(() => reviews.length).toBe(2);
    expect(reviews[1]).toEqual({ id: "alert-3", body: { decision: "reject", comment: "La cláusula no aplica a este alcance" } });
    await expect(status("alert-3")).toContainText("No procede");
    await expectNoEnglish(page);
  });

  test("Ajustes: «Fase del proyecto» se guarda por PATCH y el badge de Resumen la refleja", async ({ page }) => {
    await mockApi(page, b1List(5));
    let project: Record<string, unknown> = {
      id: PROJECT, name: "Planta solar", status: "active", phase: null, version: 1, currency: "EUR",
    };
    let patched: Record<string, unknown> | null = null;
    await page.route(route(`/projects/${PROJECT}`), async (r) => {
      if (r.request().method() === "PATCH") {
        patched = r.request().postDataJSON() as Record<string, unknown>;
        project = { ...project, phase: patched.phase, version: 2 };
      }
      await r.fulfill({ json: project });
    });
    await page.goto(`/projects/${PROJECT}/settings`);
    await page.getByLabel("Fase del proyecto").selectOption("NEGOCIACION");
    await page.getByRole("button", { name: /save project settings/i }).click();
    await expect(page.getByText("Ajustes guardados.")).toBeVisible();
    expect(patched).toMatchObject({ phase: "NEGOCIACION" });
    await page.goto(`/projects/${PROJECT}`);
    await expect(page.getByTestId("report-phase")).toContainText("Fase: Negociación pre-firma");
  });

  test("Evidencia: a large scanned PDF (74 pages, ~37 MB) renders once, citations never refetch it and the scan notice shows", async ({ page }) => {
    test.setTimeout(180_000);
    await mockApi(page, b1List(5));
    const pdf = buildScannedPdf();
    expect(pdf.length, "fixture is a C1-sized scan").toBeGreaterThan(30 * 1024 * 1024);
    let downloads = 0;
    await page.route(new RegExp(`${API}/documents/[^/]+/download`), (r) => {
      downloads += 1;
      return r.fulfill({ status: 200, contentType: "application/pdf", body: pdf });
    });
    await page.goto(`/projects/${PROJECT}/evidence?documentId=${B1_DOC}`);
    await expect(page.locator(".react-pdf__Page canvas").first()).toBeVisible({ timeout: 90_000 });
    await expect(page.getByText("74", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("Cargando el documento…")).toHaveCount(0);
    const quotes = page.getByTestId("document-quotes");
    await expect(quotes).toContainText("Citas de este documento (5)");
    // F6: three citation clicks only move page + highlight; the PDF is downloaded exactly once.
    for (const index of [0, 1, 2]) {
      await quotes.locator(`[data-testid^="document-finding-"]`).nth(index).click();
      await expect(page.locator(".react-pdf__Page canvas").first()).toBeVisible({ timeout: 90_000 });
    }
    // The scan has no text layer: the literal quote and the scanned-contract notice are shown instead.
    await expect(page.getByTestId("scanned-quote-panel")).toContainText("Contrato escaneado: la cita está en esta página");
    await expect(page.getByTestId("scanned-quote-text")).not.toBeEmpty();
    expect(downloads, "requests to /documents/{id}/download").toBe(1);
  });
});
