/**
 * Capturas 02 y 06 contra el PILOTO: el estado de revisión de la guía de la primera sesión.
 *
 * El carril aislado no puede producirlo (no publica `selective_reviews` ni avisos con metadatos),
 * así que estas dos se capturan donde el pipeline real sí genera hallazgos: la deployment del
 * piloto, con la IA real y sin ningún sembrado.
 *
 * Nada se sustituye: si la guía no se queda en «Paso 4 de 6», la prueba lo anota y falla, y se
 * declara en la PR.
 */
import path from "node:path";

import { expect, test, type Browser, type BrowserContext, type Page, type TestInfo } from "@playwright/test";

import { alertToFinding } from "../../../lib/pilot-review/alert-contract";
import { needsDecision } from "../../../lib/pilot-review/findings";
import { approveSyntheticReviewThroughUi } from "./support/nightly-synthetic-review";
import { openProjects, signInWithClerk } from "./support/p0b-auth";
import { Pj01RunRecorder } from "./support/pj01/run-recorder";
import { uploadDocumentThroughUi } from "./support/pj01/upload";

const FIXTURE_DIR = path.join(process.cwd(), "src", "tests", "e2e", "test-data", "triplet");
const PJ01_DIR = path.join(process.cwd(), "src", "tests", "e2e", "test-data", "pj01");
const OUT_DIR = path.join(process.cwd(), "capturas-primera-sesion");

const DESKTOP = { width: 1440, height: 900 };
const MOBILE = { width: 390, height: 844 };

const runTag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`.toUpperCase();
const projectName = (kind: string): string => `Capturas piloto ${kind} ${runTag}`;
const projectCode = (kind: string): string => `CP${kind.slice(0, 2).toUpperCase()}${runTag}`;

// La IA real tarda: se da margen de sobra a cada documento.
const DOCUMENT_BUDGET_MS = 900_000;

/** Los dos contratos del triplete. */
const CONTRACTS = ["triplet-contract.docx", "contract-a.pdf"];

async function openSection(page: Page, projectId: string, section: string): Promise<void> {
  await page.goto(`/projects/${projectId}/${section}`);
  await expect(page.locator("#main-content")).toBeVisible({ timeout: 30_000 });
}

function documentRow(page: Page, filename: string) {
  return page
    .getByTestId(/^document-row-/)
    .filter({ has: page.getByTestId("document-name").filter({ hasText: filename }) });
}

async function expectDocumentState(page: Page, filename: string, state: RegExp): Promise<void> {
  // En el piloto el proyecto ya puede tener una versión anterior del mismo documento (por ejemplo
  // la que quedó bloqueada), así que se exige que ALGUNA de sus filas llegue al estado esperado,
  // no que la fila sea única.
  await expect
    .poll(
      async () => {
        const badges = documentRow(page, filename).getByTestId("document-status-badge");
        const texts = await badges.allInnerTexts();
        return texts.some((text) => state.test(text));
      },
      { timeout: DOCUMENT_BUDGET_MS, message: `${filename} debe llegar a ${state}` },
    )
    .toBe(true);
}

/**
 * Estado real de la autorización de IA del proyecto, leído de la API (no de una promesa).
 * Sin `granted`, los documentos nacen bloqueados y la pasada no sirve: se aborta antes de subir.
 */
async function readAiAuthorization(page: Page, projectId: string) {
  return page.evaluate(async (id) => {
    const token = await window.Clerk?.session?.getToken();
    const response = await fetch(`/api/v1/projects/${id}/document-ai-authorization`, {
      headers: { Authorization: `Bearer ${token ?? ""}` },
    });
    const body: any = await response.json().catch(() => null);
    return {
      status: response.status,
      effective: body?.effective ?? null,
      ultimaDecision: body?.last_decision_kind ?? null,
      ultimaDecisionAt: body?.last_decision_at ?? null,
      referencia: body?.last_decision_authorization_ref ?? null,
      admins: body?.assigned_admins ?? null,
    };
  }, projectId);
}

/** Resumen de lo que publica la API de alertas: revisiones selectivas y alertas. */
async function readAlertsSummary(page: Page, projectId: string) {
  return page.evaluate(async (id) => {
    const token = await window.Clerk?.session?.getToken();
    // El servidor de desarrollo compila las rutas del proxy bajo demanda y la primera petición a
    // una ruta puede caerse; se reintenta antes de darla por perdida.
    let response: Response | null = null;
    for (let intento = 0; intento < 3; intento += 1) {
      try {
        response = await fetch(`/api/v1/alerts/projects/${id}`, {
          headers: { Authorization: `Bearer ${token ?? ""}` },
        });
        break;
      } catch (error) {
        if (intento === 2) return { error: String((error as Error)?.message ?? error) };
        await new Promise((resolve) => setTimeout(resolve, 2_000));
      }
    }
    if (!response) return { error: "sin respuesta" };
    const body: any = await response.json().catch(() => null);
    const reviews = Array.isArray(body?.selective_reviews) ? body.selective_reviews : [];
    const items = Array.isArray(body?.items) ? body.items : null;
    return {
      status: response.status,
      alertas: items ? items.length : null,
      clavesAlerta: items && items[0] ? Object.keys(items[0]) : null,
      items,
      revisiones: reviews,
      revisionesSelectivas: reviews.length,
      hallazgosPorRevision: reviews.map((review: any) => ({
        documento: review?.document_id ?? null,
        hallazgos: review?.finding_count ?? null,
      })),
    };
  }, projectId);
}

/**
 * Reproduce con las mismas funciones que usa la guía cuántos hallazgos cuentan como decisión
 * pendiente. Si sale 0 con hallazgos publicados, el paso 4 se da por hecho sin que el comprador
 * haya decidido nada: hay que saber por qué antes de declarar nada.
 */
function pendingDecisionsOf(resumen: any): Record<string, unknown> {
  const items: any[] = Array.isArray(resumen?.items) ? resumen.items : [];
  const revisiones: any[] = Array.isArray(resumen?.revisiones) ? resumen.revisiones : [];
  const findings = items.flatMap((alert, index) => {
    const finding = alertToFinding(alert, index);
    return finding ? [finding] : [];
  });
  return {
    alertas: items.length,
    hallazgosDerivados: findings.length,
    revisiones: revisiones.map((review: any) => {
      const revision = review?.document_revision_id ?? null;
      const deEsta = findings.filter((finding) => finding.revisionId === revision);
      return {
        revision,
        hallazgos: deEsta.length,
        conDecisionPendiente: deEsta.filter((finding) => needsDecision(finding)).length,
        porTipo: deEsta.reduce<Record<string, number>>((acc, finding) => {
          const key = `${finding.severity}/${finding.type}/${finding.decision ? "decidido" : "sin decidir"}`;
          acc[key] = (acc[key] ?? 0) + 1;
          return acc;
        }, {}),
      };
    }),
    sinRevision: findings.filter((finding) => !revisiones.some((review: any) => review?.document_revision_id === finding.revisionId)).length,
  };
}

async function createProject(page: Page, kind: string): Promise<string> {
  const name = projectName(kind);
  await openProjects(page);
  await page.goto("/projects/new");
  await expect(page).toHaveURL(/\/projects\?create=1/, { timeout: 30_000 });
  const wizard = page.getByRole("dialog", { name: "Crear proyecto" });
  await expect(wizard, "el asistente de creación debe abrirse").toBeVisible();
  await wizard.getByTestId("project-name-input").fill(name);
  await wizard.getByTestId("project-code-input").fill(projectCode(kind));
  await wizard.getByTestId("project-type-select").selectOption("building");
  await wizard.getByRole("button", { name: "Siguiente paso" }).click();
  await wizard.getByTestId("client-name-input").fill("Cliente sintético de las capturas");
  await wizard.getByTestId("currency-select").selectOption("EUR");
  await wizard.getByRole("button", { name: "Revisar proyecto" }).click();
  await expect(wizard.getByTestId("review-name")).toHaveText(name);
  await wizard.getByRole("button", { name: "Crear proyecto", exact: true }).click();
  await expect(page).toHaveURL(/\/projects\/[0-9a-f-]{36}\/documents/, { timeout: 60_000 });
  await expect(page.getByTestId("documents-page")).toBeVisible({ timeout: 30_000 });
  const projectId = page.url().match(/\/projects\/([0-9a-f-]{36})\//)?.[1];
  if (!projectId) throw new Error("FS_CAPTURAS_PROJECT_ID_UNRESOLVED");
  console.log(`capturas: proyecto ${kind} ${name} id=${projectId}`);
  return projectId;
}

/** Las tres familias, con dos contratos distintos: cada contrato deja su hallazgo. */
const DOCUMENTS = [
  { file: path.join(FIXTURE_DIR, "triplet-contract.docx"), type: "contract" },
  { file: path.join(PJ01_DIR, "contract-a.pdf"), type: "contract" },
  // Contrato sintético con cláusulas que el motor debe marcar como bloqueantes (responsabilidad
  // ilimitada, penalización sin tope, sin seguro): es lo que hace que el paso 4 exista.
  { file: path.join(PJ01_DIR, "contract-critical.pdf"), type: "contract" },
  { file: path.join(FIXTURE_DIR, "triplet-budget.xlsx"), type: "budget" },
  { file: path.join(FIXTURE_DIR, "triplet-schedule.xlsx"), type: "schedule" },
] as const;

/**
 * Qué documentos se suben. En el piloto el DOCX no se puede analizar (el motor review_global_v1
 * necesita mapa físico de páginas y el DOCX no lo tiene), así que el recorrido se hace con PDF y
 * XLSX: `PILOT_DOCUMENTOS=contract-a.pdf,triplet-budget.xlsx,triplet-schedule.xlsx`.
 */
function documentsToUpload(): ReadonlyArray<{ file: string; type: string }> {
  const only = (process.env.PILOT_DOCUMENTOS ?? "")
    .split(",")
    .map((name) => name.trim())
    .filter(Boolean);
  if (only.length === 0) return DOCUMENTS;
  return DOCUMENTS.filter((document) => only.includes(path.basename(document.file)));
}

async function uploadTriplet(page: Page, projectId: string): Promise<Record<string, string>> {
  const recorder = Pj01RunRecorder.fromEnv();
  const uploaded: Record<string, string> = {};
  for (const document of documentsToUpload()) {
    const result = await uploadDocumentThroughUi(page, recorder, {
      projectId,
      filePath: document.file,
      documentType: document.type,
    });
    uploaded[path.basename(document.file)] = result.documentId;
    console.log(`capturas: subido ${path.basename(document.file)} document=${result.documentId}`);
  }
  await openSection(page, projectId, "documents");
  for (const document of documentsToUpload()) {
    await expectDocumentState(page, path.basename(document.file), /analy[sz]ed|parsed|analiz|procesad|revisi/i);
  }
  return uploaded;
}

/**
 * Siembra dos hallazgos pendientes para poder fotografiar el estado 02.
 *
 * SOLO EVIDENCIA Y SOLO SI SE PIDE (`CAPTURE_SEED_FINDINGS=1`). Con el adaptador sintético N4 no
 * quedan decisiones pendientes tras aprobar el contrato y la coherencia no levanta avisos, así que
 * la guía salta del paso 3 al 5. Los hallazgos sembrados van marcados en la base con
 * `seeded_for_captures` y el motivo; en producción los produce la IA real. Nunca se presenta esta
 * pantalla como si viniera del modelo.
 */
// En el piloto NO se siembra nada: los hallazgos los produce la IA real. Si no aparecen, el
// estado no se reproduce y se declara.

/**
 * Evalúa la coherencia del triplete: es el producto quien levanta los avisos, y de ellos salen los
 * hallazgos que la guía cuenta como pendientes de decidir. Sin esto la guía no tiene nada que
 * revisar y salta del paso 3 al 5.
 */
async function evaluateCoherence(page: Page, projectId: string): Promise<string[]> {
  await openSection(page, projectId, "coherence");
  const evaluate = page.getByRole("button", { name: /^evaluar coherencia$/i });
  await expect(evaluate, "el triplete completo habilita la evaluación").toBeEnabled({ timeout: 90_000 });
  const answered = page.waitForResponse(
    (response) => response.request().method() === "POST" && /\/coherence\/evaluate/.test(response.url()),
    { timeout: 180_000 },
  );
  await evaluate.click();
  const response = await answered;
  expect(response.status(), "la evaluación de coherencia debe aceptarse").toBeLessThan(300);
  const body = (await response.json()) as { alerts?: { rule_id?: string; severity?: string }[] };
  const rules = (body.alerts ?? []).map((alert) => `${alert.rule_id ?? "?"}(${alert.severity ?? "?"})`);
  console.log(`capturas: coherencia ${rules.join(", ") || "sin avisos"}`);
  return rules;
}

/** Aprueba en la cola de revisión los hallazgos pendientes de un contrato. */
async function decideFindings(page: Page, projectId: string, filename: string): Promise<boolean> {
  // El aprobador sintético exige C2PRO_AI_MOCK=1 y una fila de revisión canónica de la generación
  // esperada. En el piloto la IA es real: la decisión la toma el comprador en la cola de revisión y
  // el recorrido se fotografía con los hallazgos pendientes, que es el estado «Paso 4 de 6».
  if (process.env.C2PRO_AI_MOCK !== "1") {
    console.log(
      `capturas-piloto: hallazgos de ${filename} sin decidir de forma automática (IA real); el paso 4 queda pendiente, que es lo que se fotografía`,
    );
    return false;
  }
  await openSection(page, projectId, "documents");
  const row = documentRow(page, filename);
  const cta = row.getByTestId("document-review-cta");
  if ((await cta.count()) === 0) return false;
  const listed = await page.evaluate(async (id) => {
    const token = await window.Clerk?.session?.getToken();
    const response = await fetch(`/api/v1/projects/${id}/documents?limit=100`, {
      headers: { Authorization: `Bearer ${token ?? ""}` },
    });
    const payload = (await response.json()) as { items?: { id: string; filename: string }[] };
    return payload.items ?? [];
  }, projectId);
  const match = listed.find((item) => item.filename === filename);
  if (!match) throw new Error(`FS_CAPTURAS_DOCUMENT_NOT_LISTED: ${filename}`);
  const response = await approveSyntheticReviewThroughUi(page, {
    projectId,
    documentId: match.id,
    expectedGeneration: 1,
    openReview: () => cta.first().click(),
  });
  expect(response.status(), `la decisión de ${filename} debe aceptarse`).toBeLessThan(300);
  return true;
}

async function approveWbs(page: Page, projectId: string): Promise<void> {
  await openSection(page, projectId, "wbs");
  await expect(page.getByTestId("governed-wbs-change-sets-panel")).toBeVisible({ timeout: 60_000 });
  await page.getByLabel("New change set title").fill("WBS de la primera sesión");
  await page.getByRole("button", { name: "Create draft" }).first().click();
  const tree = page.getByTestId("governed-wbs-candidate-tree");
  await page.getByLabel("Candidate node code").fill("1");
  await page.getByLabel("Candidate node name").fill("Obra de la primera sesión");
  await page.getByRole("button", { name: "Add candidate node" }).click();
  await expect(tree).toContainText("Obra de la primera sesión", { timeout: 60_000 });
  await page.getByLabel("Candidate node code").fill("1.2");
  await page.getByLabel("Candidate node name").fill("Estructura metálica");
  await page.getByLabel("Candidate parent").selectOption({ index: 1 });
  await page.getByRole("button", { name: "Add candidate node" }).click();
  await expect(tree).toContainText("Estructura metálica", { timeout: 60_000 });
  await page.getByRole("button", { name: "Submit for review" }).click();
  await expect(page.getByTestId("governed-wbs-decision-panel")).toBeVisible({ timeout: 90_000 });
  await page.getByRole("button", { name: "Approve submitted change set" }).click();
  // El rótulo de autoridad se pinta en inglés («Approved WBS Baseline #1») y por eso no sirve como
  // prueba de que la WBS quedó aprobada: se comprueba la autoridad de verdad, por API.
  await expect
    .poll(
      async () =>
        page.evaluate(async (id) => {
          const token = await window.Clerk?.session?.getToken();
          const response = await fetch(`/api/v1/projects/${id}/wbs`, {
            headers: { Authorization: `Bearer ${token ?? ""}` },
          });
          const body = (await response.json()) as { authority?: { approved?: boolean } };
          return Boolean(body?.authority?.approved);
        }, projectId),
      { timeout: 120_000, message: "la WBS debe quedar aprobada de verdad, no solo en el rótulo" },
    )
    .toBe(true);
}

async function registerPackage(page: Page, projectId: string): Promise<void> {
  await openSection(page, projectId, "procurement-plan");
  await expect(page.getByRole("heading", { name: "Paquetes" })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Nuevo paquete" }).click();
  const form = page
    .locator("form")
    .filter({ has: page.getByRole("heading", { name: "Nuevo paquete de compra" }) });
  await expect(form).toBeVisible({ timeout: 30_000 });
  await form.getByLabel("Referencia").fill("FS-P01");
  await form.getByLabel("Nombre del paquete").fill("Estructura metálica de la nave");
  await form.locator('select[name="node"]').selectOption({ label: "1.2 · Estructura metálica" });
  await form.getByRole("button", { name: "Guardar paquete" }).click();
  await expect(page.getByText("Paquete registrado.")).toBeVisible({ timeout: 60_000 });
}

async function shoot(page: Page, name: string): Promise<void> {
  const file = path.join(OUT_DIR, `${name}.png`);
  // El servidor de desarrollo monta su propio panel flotante (incidencias, indicador de ruta)
  // dentro de `nextjs-portal`. No es producto: se oculta para que la captura enseñe la pantalla.
  await page
    .addStyleTag({ content: "nextjs-portal{display:none !important}" })
    .catch(() => undefined);
  await page.waitForTimeout(200);
  await page.screenshot({ path: file, fullPage: true });
  console.log(`capturas: ${file}`);
}

async function cleanPage(
  browser: Browser,
  viewport: { width: number; height: number },
  baseURL: string,
): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext({ viewport, baseURL, locale: "es-ES", timezoneId: "Europe/Madrid" });
  const page = await context.newPage();
  await signInWithClerk(page);
  return { context, page };
}


test.describe("JAN-FS-EVIDENCIA · piloto: estado de revisión", () => {
  test("captura el paso de revisión en escritorio y móvil", async ({ browser, baseURL }, testInfo) => {
    test.setTimeout(3_600_000);
    const site = baseURL ?? "https://c2pro-jv1-uat-aigen.vercel.app";

    const desktop = await cleanPage(browser, DESKTOP, site);
    const page = desktop.page;

    // Diagnóstico de navegación: cada navegación del marco principal, con URL y título.
    page.on("framenavigated", (frame) => {
      if (frame === page.mainFrame()) console.log(`NAV_PILOTO ${frame.url()}`);
    });

    // La autorización de IA del piloto es POR PROYECTO: un proyecto recién creado nace bloqueado.
    // Si se indica un proyecto ya autorizado, se usa ese en vez de crear otro.
    const existingProject = process.env.PILOT_CAPTURE_PROJECT_ID?.trim();
    const projectId = existingProject ? existingProject : await createProject(page, "piloto");
    console.log(`capturas-piloto: proyecto ${projectId}${existingProject ? " (existente)" : " (nuevo)"}`);

    // Autorización de IA del proyecto: se mide en la API antes de subir nada. Sin «granted» no se
    // sube ni un documento (nacerían bloqueados y cada intento gasta presupuesto del piloto).
    const autorizacion = await readAiAuthorization(page, projectId);
    console.log(`PILOTO_AUTORIZACION_IA ${JSON.stringify(autorizacion)}`);
    if (autorizacion.effective !== "granted") {
      throw new Error(
        `PILOTO_SIN_AUTORIZACION_IA: el proyecto ${projectId} dice «${autorizacion.effective ?? autorizacion.status}»; no se sube nada`,
      );
    }
    console.log(`capturas-piloto: tras firmar, URL=${page.url()} título=${await page.title()}`);

    // ¿El proyecto es visible para esta sesión? Es la diferencia entre «no está en el tenant» y
    // «el guardián de sesión redirige».
    // Diagnóstico, no requisito: si esta lectura falla (por ejemplo, el servidor de desarrollo
    // todavía está compilando la ruta), se anota y el recorrido sigue. La visibilidad real del
    // proyecto ya la demuestra la navegación directa de la línea siguiente.
    const visibilidad = await page.evaluate(async (id) => {
      const token = await window.Clerk?.session?.getToken();
      const response = await fetch("/api/v1/projects", {
        headers: { Authorization: `Bearer ${token ?? ""}` },
      });
      const body: any = await response.json().catch(() => null);
      const rows = (body?.items ?? body?.projects ?? []) as any[];
      const ids = rows.map((row) => row.id);
      return {
        status: response.status,
        proyectos: ids.length,
        incluyeElProyecto: ids.includes(id),
        organizacionActiva: window.Clerk?.organization?.id ?? null,
        membresias: (window.Clerk?.user?.organizationMemberships ?? []).length,
        sesion: window.Clerk?.session?.status ?? null,
      };
    }, projectId).catch((error: unknown) => ({
      error: String((error as Error)?.message ?? error),
    }));
    console.log(`DIAGNOSTICO_PILOTO ${JSON.stringify(visibilidad)}`);

    const respuestaDirecta = await page.goto(`/projects/${projectId}/documents`);
    console.log(
      `capturas-piloto: goto directo estado=${respuestaDirecta?.status() ?? "?"} URL=${page.url()} título=${await page.title()}`,
    );
    // En el proyecto del piloto los documentos ya están subidos: con PILOT_SKIP_UPLOAD=1 no se
    // vuelven a subir (cada subida añade filas y dispara análisis que cuestan presupuesto).
    // La variable del repo llega como «true», no como «1»: comparar solo con "1" volvía a subir el
    // triplete en cada pasada y gastaba presupuesto del piloto.
    const uploads = ["1", "true", "yes", "si", "sí"].includes(
      (process.env.PILOT_SKIP_UPLOAD ?? "").trim().toLowerCase(),
    )
      ? ({} as Record<string, string>)
      : await uploadTriplet(page, projectId);
    const alertasTrasAnalisis = await readAlertsSummary(page, projectId);
    console.log(`PILOTO_ALERTAS_TRAS_ANALISIS ${JSON.stringify({ ...alertasTrasAnalisis, items: undefined, revisiones: undefined })}`);
    console.log(`PILOTO_HALLAZGOS ${JSON.stringify(pendingDecisionsOf(alertasTrasAnalisis))}`);
    const contratos = CONTRACTS.filter((name) => documentsToUpload().some((d) => path.basename(d.file) === name));
    for (const name of contratos) {
      const decided = await decideFindings(page, projectId, name);
      console.log(`capturas-piloto: revisión de ${name} decidida=${decided ? "sí" : "no había"}`);
    }
    // Repetir la evaluación de coherencia añade avisos duplicados al proyecto del piloto sin aportar
    // nada: si ya se evaluó en un pase anterior, se cita ese pase y no se vuelve a lanzar.
    const saltarCoherencia = ["1", "true", "yes", "si", "sí"].includes(
      (process.env.PILOT_SKIP_COHERENCE ?? "").trim().toLowerCase(),
    );
    const rules = saltarCoherencia
      ? (console.log("capturas-piloto: coherencia ya evaluada en el pase anterior; no se repite"), [] as string[])
      : await evaluateCoherence(page, projectId);
    const alertasTrasCoherencia = await readAlertsSummary(page, projectId);
    console.log(`PILOTO_ALERTAS_TRAS_COHERENCIA ${JSON.stringify({ ...alertasTrasCoherencia, items: undefined, revisiones: undefined })}`);
    console.log(`PILOTO_HALLAZGOS_COHERENCIA ${JSON.stringify(pendingDecisionsOf(alertasTrasCoherencia))}`);
    // La guía solo sabe que hay hallazgos pendientes si su lectura de alertas responde. Contra el
    // servidor de desarrollo esa primera lectura puede caerse (el proxy compila la ruta bajo
    // demanda) y entonces la guía daría la revisión por hecha. Se recarga hasta que responda: es
    // esperar datos, no forzar el estado.
    let progress = "";
    const limite = Date.now() + 180_000;
    await openSection(page, projectId, "documents");
    while (Date.now() < limite) {
      if ((await page.getByTestId("buyer-first-session").count()) > 0) {
        progress = (await page.getByTestId("first-session-progress").innerText().catch(() => "")).trim();
        if (progress === "Paso 4 de 6") break;
      }
      await page.reload();
      await page.waitForTimeout(3_000);
    }
    const pasosGuia = await page
      .locator('[data-testid^="first-session-step-"]')
      .evaluateAll((nodes) => nodes.map((node) => `${node.getAttribute("data-testid")}:${node.getAttribute("data-state")}`))
      .catch(() => [] as string[]);
    const textoPasos = await page.getByTestId("first-session-steps").innerText().catch(() => "");
    console.log(
      `PILOTO_GUIA_PASOS ${JSON.stringify({ progress, estados: pasosGuia, texto: textoPasos.replace(/\n/g, " | ") })}`,
    );
    await expect(page.getByTestId("buyer-first-session")).toBeVisible({ timeout: 120_000 });
    testInfo.annotations.push({
      type: "estado-2",
      description: `coherencia: ${rules.join(", ") || "sin avisos"}; la guía dice «${progress}»`,
    });
    if (progress !== "Paso 4 de 6") {
      throw new Error(
        `PILOTO_ESTADO_02_NO_REPRODUCIDO: la guía dice «${progress}» con coherencia ${rules.join(", ") || "sin avisos"}`,
      );
    }
    await expect(page.getByTestId("first-session-step-review")).toHaveAttribute("data-state", "now");
    await expect(page.getByTestId("first-session-action-review")).toHaveText("Abrir la revisión");
    await shoot(page, "02-escritorio-revision");
    await desktop.context.close();

    const mobile = await cleanPage(browser, MOBILE, site);
    await openSection(mobile.page, projectId, "documents");
    await expect(mobile.page.getByTestId("buyer-first-session")).toBeVisible({ timeout: 120_000 });
    await expect(mobile.page.getByTestId("first-session-progress")).toHaveText("Paso 4 de 6", { timeout: 120_000 });
    // En móvil el paso 4 queda por debajo del pliegue: se lleva a la vista para que la captura
    // enseñe el paso con su botón, no solo el encabezado de la guía.
    await mobile.page.getByTestId("first-session-step-review").scrollIntoViewIfNeeded().catch(() => {});
    await shoot(mobile.page, "06-movil-revision");
    await mobile.context.close();

    testInfo.annotations.push({
      type: "capturas",
      description: JSON.stringify({ proyecto: projectId, carpeta: OUT_DIR, coherencia: rules }),
    });
  });
});
