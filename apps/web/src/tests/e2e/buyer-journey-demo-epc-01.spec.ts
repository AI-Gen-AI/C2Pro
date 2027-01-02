/**
 * M-5 — El recorrido del comprador, de una pasada, sobre el proyecto sintético Demo-EPC-01.
 *
 * Lo que hace el cliente, en el orden en que lo hace: abre su proyecto, sube el contrato, ve que
 * el análisis está bloqueado por falta de autorización de IA, concede esa autorización, mira los
 * hallazgos, el plan de compras con sus tres importes, el calendario de compras y las alertas.
 *
 * QUÉ ES REAL: el navegador, Next.js, FastAPI, PostgreSQL, el contrato sintético de
 * `test-data/triplet` y cada petición entre ellos. Nada está mockeado en la ruta: este recorrido
 * no usa `page.route`, a diferencia del wedge de FRT-192.
 *
 * QUÉ NO PRUEBA: que el proveedor de IA acierte. Con `C2PRO_AI_MOCK=1` el pipeline no llega a la
 * puerta de egreso (el extractor N4 devuelve fixtures antes de `bind_document_egress`), así que el
 * bloqueo por falta de consentimiento solo se puede observar con la puerta real. Cada etapa que el
 * entorno no puede producir se declara PENDIENTE con su motivo, se anota en el informe de Playwright
 * y se imprime en el log: nunca se da por hecha ni se salta en silencio.
 *
 * ENTORNOS
 * - CI (backend local, `C2PRO_AI_MOCK=1`): todas las etapas menos el bloqueo, que queda PENDIENTE.
 * - Piloto (M-3): `PLAYWRIGHT_BASE_URL=https://<piloto>`, `PLAYWRIGHT_SKIP_WEBSERVER=1` y
 *   `BUYER_JOURNEY_AI_GATE=real`. Ahí el bloqueo se exige, y la concesión del consentimiento es la
 *   que desbloquea el análisis de verdad.
 * - `BUYER_JOURNEY_PROJECT` cambia el nombre del proyecto si el piloto usa otro.
 *
 * DATOS: solo sintéticos. El proyecto y sus paquetes los siembra
 * `apps/api/tests/e2e_seed/seed_demo_epc_01.py`; el contrato es un fixture del repositorio.
 */
import path from "node:path";

import { expect, test, type Page, type TestInfo } from "@playwright/test";

import { establishAuthenticatedSession } from "./support/p0b-auth";
import { Pj01RunRecorder } from "./support/pj01/run-recorder";
import { uploadDocumentThroughUi } from "./support/pj01/upload";

const PROJECT_NAME = process.env.BUYER_JOURNEY_PROJECT ?? "Demo-EPC-01";
const CONTRACT_FILE = path.join(
  process.cwd(),
  "src",
  "tests",
  "e2e",
  "test-data",
  "triplet",
  "triplet-contract.docx",
);
const CONTRACT_NAME = path.basename(CONTRACT_FILE);

/** La puerta de egreso se exige solo donde existe: el piloto, con proveedor real. */
const AI_GATE_IS_REAL = process.env.BUYER_JOURNEY_AI_GATE === "real";
/** El adaptador N4 sintético del Nightly reconoce este contrato y devuelve un hallazgo verificado. */
const SYNTHETIC_FINDINGS = process.env.C2PRO_NIGHTLY_SYNTHETIC_N4_FIXTURE === "1";

const ANALYSIS_BUDGET_MS = 240_000;
const SEEDED_ALERT_TITLE = "Desviación de presupuesto con evidencia documental";

/**
 * Una etapa que este entorno no puede producir. Se imprime en el log de CI y queda como anotación
 * del informe: la prueba no falla, pero tampoco dice que la etapa se haya cumplido.
 */
function pendingStage(testInfo: TestInfo, stage: string, reason: string): void {
  testInfo.annotations.push({ type: "pendiente", description: `${stage}: ${reason}` });
  console.log(`PENDIENTE M-5 ${stage}: ${reason}`);
}

async function openSeededProject(page: Page): Promise<string> {
  const seeded = (): ReturnType<typeof page.locator> =>
    page.locator('a[href^="/projects/"]').filter({ hasText: PROJECT_NAME }).first();
  await page.goto("/projects");
  // La lista se pide al montar: si la primera lectura llega antes de que el proyecto esté
  // indexado, se relee una vez en lugar de dar por hecho que no existe.
  try {
    await expect(seeded(), `el proyecto sintético ${PROJECT_NAME} debe estar en la lista`).toBeVisible({
      timeout: 30_000,
    });
  } catch {
    await page.reload();
    await expect(seeded(), `el proyecto sintético ${PROJECT_NAME} debe estar en la lista tras releer`).toBeVisible({
      timeout: 30_000,
    });
  }
  const link = seeded();
  await link.click();
  await page.waitForURL(/\/projects\/[0-9a-f-]{36}(?:[/?#]|$)/i, { timeout: 30_000 });
  const projectId = page.url().match(/\/projects\/([0-9a-f-]{36})/i)?.[1];
  expect(projectId, "la URL del proyecto debe traer su identificador").toBeTruthy();
  return projectId as string;
}

async function openProjectSection(page: Page, projectId: string, section: string): Promise<void> {
  await page.goto(`/projects/${projectId}/${section}`);
  await expect(page.locator("#main-content")).toBeVisible({ timeout: 30_000 });
}

function documentRow(page: Page, filename: string) {
  return page
    .getByTestId(/^document-row-/)
    .filter({ has: page.getByTestId("document-name").filter({ hasText: filename }) });
}

test.describe("M-5 recorrido del comprador (Demo-EPC-01)", () => {
  test("sube el contrato, autoriza la IA y revisa plan, calendario y alertas", async ({ page }, testInfo) => {
    test.setTimeout(900_000);
    const recorder = Pj01RunRecorder.fromEnv();

    // ── 1. El comprador entra y abre su proyecto ──────────────────────────────────────────
    await establishAuthenticatedSession(page);
    const projectId = await openSeededProject(page);
    console.log(`M-5 proyecto=${PROJECT_NAME} id=${projectId}`);

    // ── 2. Sube el contrato por la misma pantalla que usará el cliente ────────────────────
    await openProjectSection(page, projectId, "documents");
    const upload = await uploadDocumentThroughUi(page, recorder, {
      projectId,
      filePath: CONTRACT_FILE,
      documentType: "contract",
    });
    console.log(
      `M-5 contrato subido document=${upload.documentId} task=${upload.taskId ?? "sin tarea"} http=${upload.httpStatus}`,
    );
    // La subida puede dejar el diálogo abierto con su propio mensaje: el registro se lee de una
    // carga limpia, que es lo que ve quien vuelve a entrar a la página.
    await openProjectSection(page, projectId, "documents");
    const row = documentRow(page, CONTRACT_NAME);
    await expect(row, "el contrato subido debe aparecer en el registro").toBeVisible({
      timeout: 30_000,
    });

    // ── 3. El bloqueo por falta de autorización de IA ─────────────────────────────────────
    let blockedByAiGate = false;
    if (AI_GATE_IS_REAL) {
      const failure = row.getByTestId("document-processing-failure");
      await expect(failure, "sin consentimiento el documento queda bloqueado, no analizado").toBeVisible({
        timeout: ANALYSIS_BUDGET_MS,
      });
      await expect(failure).toContainText("Bloqueado: falta autorización de IA");
      await expect(
        row.getByTestId("document-status-badge"),
        "un documento bloqueado nunca se presenta como analizado",
      ).not.toHaveText(/^Analizado$/);
      blockedByAiGate = true;
      console.log("M-5 bloqueo de IA observado con la puerta real");
    } else {
      pendingStage(
        testInfo,
        "bloqueo de IA",
        "C2PRO_AI_MOCK=1: el extractor N4 devuelve fixtures antes de la puerta de egreso, así que " +
          "el pipeline no puede bloquear. Se exige con BUYER_JOURNEY_AI_GATE=real contra el piloto (M-3).",
      );
      console.log(
        `M-5 estado del documento sin puerta real: ${await row.getByTestId("document-status-badge").innerText()}`,
      );
    }

    // ── 4. Concede el consentimiento desde la pantalla del proyecto ───────────────────────
    await openProjectSection(page, projectId, "settings/ai-consent");
    const consentPage = page.getByTestId("project-ai-consent-page");
    await expect(consentPage, "la pantalla de autorización de IA debe cargar").toBeVisible({
      timeout: 30_000,
    });
    const consentState = page.getByTestId("project-ai-consent-state");
    await expect(consentState).toBeVisible({ timeout: 30_000 });

    if ((await consentState.innerText()).includes("Autorizado")) {
      console.log("M-5 consentimiento ya concedido en una pasada anterior: se comprueba, no se repite");
    } else {
      await expect(consentState, "un proyecto recién sembrado empieza sin autorizar").toContainText(
        "Sin autorizar",
      );
      await expect(
        page.getByTestId("project-ai-consent-no-evidence"),
        "el sembrado debe dejar una autorización de cliente vigente; sin ella no hay nada que conceder",
      ).toHaveCount(0);
      const grant = page.getByTestId("project-ai-consent-grant");
      await expect(grant, "un administrador de IA del proyecto debe poder conceder").toBeEnabled({
        timeout: 30_000,
      });
      await grant.click();
      await expect(consentState, "tras conceder, el estado tiene que ser Autorizado").toContainText(
        "Autorizado",
        { timeout: 30_000 },
      );
    }
    await expect(page.getByTestId("project-ai-consent-last-decision")).toContainText(
      /concesión|Concesión/,
    );

    // ── 5. Los hallazgos del contrato ────────────────────────────────────────────────────
    await openProjectSection(page, projectId, "documents");
    const contractRow = documentRow(page, CONTRACT_NAME);
    if (blockedByAiGate) {
      // El reintento reevalúa la puerta contra el consentimiento que se acaba de conceder.
      await contractRow
        .getByRole("button", { name: `Reintentar el procesamiento de ${CONTRACT_NAME}` })
        .click();
    }
    await expect(
      contractRow.getByTestId("document-status-badge"),
      "el contrato tiene que llegar a un estado con hallazgos, sin recargar a mano",
    ).toHaveText(/Analizado|Requiere revisión/, { timeout: ANALYSIS_BUDGET_MS });

    await openProjectSection(page, projectId, "review");
    await expect(page.getByTestId("review-page"), "la cola de revisión debe cargar").toBeVisible({
      timeout: 30_000,
    });
    const reviewRows = page.locator('[id^="review-item-"]');
    const emptyQueue = page.getByTestId("review-empty");
    // La cola se llena cuando el análisis termina; el vacío también es un estado que hay que leer.
    await expect
      .poll(
        async () => ((await reviewRows.count()) > 0 ? "hallazgos" : (await emptyQueue.count()) > 0 ? "vacía" : "cargando"),
        {
          message: "la cola de revisión debe resolver a hallazgos o a su estado vacío",
          timeout: SYNTHETIC_FINDINGS || AI_GATE_IS_REAL ? 180_000 : 60_000,
        },
      )
      .not.toBe("cargando");
    const findingCount = await reviewRows.count();
    if (findingCount > 0) {
      await expect(reviewRows.first()).toBeVisible();
      console.log(`M-5 hallazgos en revisión: ${findingCount}`);
    } else if (SYNTHETIC_FINDINGS || AI_GATE_IS_REAL) {
      expect(
        findingCount,
        "con fixtures sintéticos o con IA real, el contrato analizado tiene que dejar hallazgos",
      ).toBeGreaterThan(0);
    } else {
      pendingStage(
        testInfo,
        "hallazgos",
        "sin C2PRO_NIGHTLY_SYNTHETIC_N4_FIXTURE y sin IA real no hay propuestas que revisar en esta pasada",
      );
    }

    // ── 6. El plan de compras y sus tres importes ───────────────────────────────────────
    await openProjectSection(page, projectId, "procurement-plan");
    await expect(
      page.getByRole("heading", { name: "Paquetes" }),
      "el plan de compras debe listar los paquetes del proyecto",
    ).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText("P-01", { exact: false }).first()).toBeVisible({ timeout: 30_000 });

    // ── 6. El plan de compras y sus tres importes (comprobación obligatoria) ─────────────
    // La tabla de importes está integrada (#1546): sus tres columnas son parte del recorrido y
    // fallan la prueba si desaparecen. Un importe que no existe se lee «sin dato» con su motivo;
    // nunca una celda vacía ni un cero inventado.
    // Los importes se pintan en dos tablas (por paquete y por nodo de la WBS): la cabecera existe
    // una vez en cada una, así que se exige que esté presente, no que sea única.
    for (const header of ["Contratado", "Coste previsto", "Comprado"]) {
      await expect(
        page.getByRole("columnheader", { name: header }).first(),
        `el plan tiene que enseñar la columna «${header}»`,
      ).toBeVisible({ timeout: 30_000 });
    }
    const packageCostRow = page.getByRole("row").filter({ hasText: "P-01" }).first();
    await expect(
      packageCostRow,
      "el importe comprado del paquete sembrado tiene que verse como importe, no como «sin dato»",
    ).toContainText("1.250.000,00 EUR", { timeout: 30_000 });
    await expect(
      packageCostRow,
      "sin presupuesto aprobado, contratado y coste previsto se leen «sin dato»",
    ).toContainText("sin dato");
    // El importe comprado contiene la cadena «0,00 EUR» dentro de «1.250.000,00 EUR», así que la
    // comprobación se hace celda a celda: ninguna celda es exactamente un cero.
    const cells = (await packageCostRow.locator("th, td").allInnerTexts()).map((cell) => cell.trim());
    expect(cells, "ninguna celda puede ser un cero inventado").not.toContain("0,00 EUR");
    expect(
      cells.filter((cell) => cell === "sin dato").length,
      "contratado, coste previsto, desviación y margen se leen «sin dato»",
    ).toBeGreaterThanOrEqual(2);
    console.log("M-5 tabla de importes del plan verificada: comprado con importe, resto sin dato");

    // ── 7. El calendario de compras ─────────────────────────────────────────────────────
    await expect(
      page.getByRole("heading", { name: "Calendario de compras" }),
      "el plan debe traer su calendario",
    ).toBeVisible({ timeout: 30_000 });
    const horizon = page.getByRole("tab", { name: "90 días" });
    await expect(horizon, "el calendario ofrece los horizontes de 30, 60 y 90 días").toBeVisible();
    await horizon.click();
    await expect(horizon).toHaveAttribute("aria-selected", "true");
    const scheduled = page.getByRole("list", { name: /Compras previstas en 90 días/ });
    const nothingToBuy = page.getByRole("status").filter({ hasText: /Nada que comprar/ });
    // Obligatorio: con fecha en obra y el recorrido acreditado completo en el sembrado, P-02 y
    // P-03 tienen que estar en el calendario. P-01 no: su pedido ya está emitido.
    await expect(
      scheduled,
      "el calendario tiene que situar en 90 días los paquetes P-02 y P-03 del sembrado",
    ).toBeVisible({ timeout: 30_000 });
    const scheduledText = await scheduled.innerText();
    expect(scheduledText, "P-02 debe estar en el calendario de 90 días").toContain("P-02");
    expect(scheduledText, "P-03 debe estar en el calendario de 90 días").toContain("P-03");
    expect(scheduledText, "P-01 ya tiene el pedido emitido y no debe aparecer").not.toContain("P-01");
    console.log(`M-5 compras en 90 días: ${await scheduled.getByRole("listitem").count()}`);
    expect(
      await nothingToBuy.count(),
      "con paquetes situados no puede salir el aviso de que no hay nada que comprar",
    ).toBe(0);

    // ── 8. Las alertas ─────────────────────────────────────────────────────────────────
    await openProjectSection(page, projectId, "alerts");
    await expect(
      page.getByText(SEEDED_ALERT_TITLE).first(),
      "la alerta sembrada del proyecto tiene que aparecer en Alertas",
    ).toBeVisible({ timeout: 45_000 });
  });
});
