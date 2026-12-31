/**
 * DIAGNÓSTICO — la subida se acepta en el servidor y el navegador se queda sin respuesta.
 *
 * No es una prueba de producto: es un instrumento. Sube un contrato sintético por la misma pantalla
 * que el comprador y graba, con el dominio Network de CDP, todo lo que ocurre en el tramo
 * navegador ↔ Next: petición, respuesta, cabeceras tal y como llegan, y el error de red exacto si
 * lo hay. La salida va al log del carril con el prefijo `DIAG-SUBIDA` para poder leerla.
 *
 * Nunca falla por el defecto: si la subida se acepta o no se decide por lo que dice el servidor, y
 * se informa. Lo que se busca es la causa, no un veredicto.
 */
import path from "node:path";

import { expect, test, type CDPSession, type Page } from "@playwright/test";

import { establishAuthenticatedSession } from "./support/p0b-auth";
import { Pj01RunRecorder } from "./support/pj01/run-recorder";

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

const log = (message: string): void => {
  console.log(`DIAG-SUBIDA ${message}`);
};

async function openSeededProject(page: Page): Promise<string> {
  await page.goto("/projects");
  const link = page
    .locator('a[href^="/projects/"]')
    .filter({ hasText: PROJECT_NAME })
    .first();
  await expect(link, `el proyecto sintético ${PROJECT_NAME} debe estar en la lista`).toBeVisible({
    timeout: 30_000,
  });
  await link.click();
  await page.waitForURL(/\/projects\/[0-9a-f-]{36}(?:[/?#]|$)/i, { timeout: 30_000 });
  const projectId = page.url().match(/\/projects\/([0-9a-f-]{36})/i)?.[1];
  expect(projectId, "la URL del proyecto debe traer su identificador").toBeTruthy();
  return projectId as string;
}

/** Graba con CDP todo lo que le pasa a la petición de subida. */
async function watchUpload(cdp: CDPSession): Promise<{ dump: () => void }> {
  const byRequestId = new Map<
    string,
    {
      url: string;
      method: string;
      startedAt?: number;
      requestHeaders?: Record<string, string>;
      status?: number;
      responseHeaders?: Record<string, string>;
      extraHeaders?: Record<string, string>;
      finishedAt?: number;
      dataLength?: number;
      failure?: string;
      canceled?: boolean;
      blocked?: string;
    }
  >();
  let uploadRequestId: string | null = null;

  cdp.on("Network.requestWillBeSent", (event) => {
    const isUpload =
      event.request.method === "POST" && /\/projects\/[^/]+\/documents(\?|$)/.test(event.request.url);
    byRequestId.set(event.requestId, {
      url: event.request.url,
      method: event.request.method,
      startedAt: event.timestamp,
      requestHeaders: Object.fromEntries(
        Object.entries(event.request.headers).map(([key, value]) => [
          key,
          /^(authorization|cookie)$/i.test(key) ? "(presente)" : String(value),
        ]),
      ),
    });
    if (isUpload) {
      uploadRequestId = event.requestId;
      log(`petición id=${event.requestId} url=${event.request.url}`);
    }
  });

  cdp.on("Network.responseReceived", (event) => {
    const entry = byRequestId.get(event.requestId);
    if (!entry) return;
    entry.status = event.response.status;
    entry.responseHeaders = event.response.headers as Record<string, string>;
    if (event.requestId === uploadRequestId) {
      log(`respuesta id=${event.requestId} status=${event.response.status}`);
    }
  });

  // Cabeceras tal y como llegan por el cable: aquí se ve content-length, transfer-encoding, etc.
  cdp.on("Network.responseReceivedExtraInfo", (event) => {
    const entry = byRequestId.get(event.requestId);
    if (!entry) return;
    entry.extraHeaders = event.headers as Record<string, string>;
  });

  cdp.on("Network.dataReceived", (event) => {
    const entry = byRequestId.get(event.requestId);
    if (!entry) return;
    entry.dataLength = (entry.dataLength ?? 0) + event.dataLength;
  });

  cdp.on("Network.loadingFinished", (event) => {
    const entry = byRequestId.get(event.requestId);
    if (!entry) return;
    entry.finishedAt = event.timestamp;
  });

  cdp.on("Network.loadingFailed", (event) => {
    const entry = byRequestId.get(event.requestId);
    if (!entry) return;
    entry.failure = `${event.errorText} (canceled=${String(event.canceled)}, blocked=${String(
      event.blockedReason ?? "no",
    )})`;
    if (event.requestId === uploadRequestId) {
      log(`FALLO id=${event.requestId} ${entry.failure}`);
    }
  });

  return {
    dump: () => {
      const entry = uploadRequestId ? byRequestId.get(uploadRequestId) : undefined;
      if (!entry) {
        log("no se vio ninguna petición de subida");
        return;
      }
      const elapsed =
        entry.startedAt && entry.finishedAt
          ? ((entry.finishedAt - entry.startedAt) * 1000).toFixed(1)
          : "sin cierre";
      log(`resumen url=${entry.url}`);
      log(`resumen status=${String(entry.status ?? "sin respuesta")} ms=${elapsed}`);
      log(`resumen error=${entry.failure ?? "ninguno"} bytes=${String(entry.dataLength ?? 0)}`);
      log(`resumen cabeceras-cable=${JSON.stringify(entry.extraHeaders ?? {})}`);
      log(`resumen cabeceras-respuesta=${JSON.stringify(entry.responseHeaders ?? {})}`);
      log(`resumen cabeceras-peticion=${JSON.stringify(entry.requestHeaders ?? {})}`);
    },
  };
}

test.describe("diagnóstico de la subida", () => {
  test("graba el tramo navegador ↔ Next durante una subida real", async ({ page }, testInfo) => {
    test.setTimeout(600_000);
    const recorder = Pj01RunRecorder.fromEnv();

    await establishAuthenticatedSession(page);
    const projectId = await openSeededProject(page);
    log(`proyecto=${PROJECT_NAME} id=${projectId}`);

    await page.goto(`/projects/${projectId}/documents`);
    await expect(page.locator("#main-content")).toBeVisible({ timeout: 30_000 });

    const cdp = await page.context().newCDPSession(page);
    await cdp.send("Network.enable");
    const watcher = await watchUpload(cdp);

    page.on("console", (message) => {
      if (message.type() === "error") {
        log(`consola error: ${message.text().slice(0, 300)}`);
      }
    });
    page.on("requestfailed", (request) => {
      if (/\/documents(\?|$)/.test(request.url())) {
        log(`requestfailed ${request.method()} ${request.url()} ${request.failure()?.errorText ?? ""}`);
      }
    });

    await page.getByRole("button", { name: /subir documento/i }).click();
    const surface = page.getByTestId("document-upload-surface");
    await expect(surface).toBeVisible({ timeout: 15_000 });
    await page.setInputFiles('input[type="file"]', CONTRACT_FILE);
    const typeControl = page.getByLabel(`Tipo de documento de ${path.basename(CONTRACT_FILE)}`);
    await expect(typeControl).toBeVisible({ timeout: 15_000 });
    await page.getByRole("button", { name: /^subir 1 archivo$/i }).click();

    // Se espera a que la interfaz diga algo: aceptada o fallida. Sin decidir nada por ella.
    const settled = await Promise.race([
      surface
        .innerText()
        .then((text) => text)
        .catch(() => ""),
      new Promise<string>((resolve) => setTimeout(() => resolve("(sin texto a los 45 s)"), 45_000)),
    ]).catch(() => "");
    await page
      .waitForFunction(
        () => {
          const surface = document.querySelector('[data-testid="document-upload-surface"]');
          const text = surface?.textContent ?? "";
          return /Subida aceptada|No se pudo completar la subida/.test(text);
        },
        null,
        { timeout: 60_000 },
      )
      .catch(() => log("la interfaz no llegó a decir ni aceptada ni fallida en 60 s"));

    watcher.dump();
    const surfaceText = await surface.innerText().catch(() => "(sin superficie)");
    log(`interfaz=${JSON.stringify(surfaceText.split("\n").filter(Boolean).slice(-2))}`);

    const persisted = await page.evaluate(async (id) => {
      const token = await window.Clerk?.session?.getToken();
      if (!token) return { error: "sin token" };
      const response = await fetch(`/api/v1/projects/${id}/documents?limit=100`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!response.ok) return { error: `HTTP ${response.status}` };
      const payload = (await response.json()) as { items?: { id: string; filename: string }[] };
      return { items: payload.items ?? [] };
    }, projectId);
    log(`registro=${JSON.stringify(persisted)}`);
    log(`primer-texto=${JSON.stringify(settled.slice(-200))}`);

    recorder.record("diagnosticoSubida", "grabado");
    testInfo.annotations.push({
      type: "diagnostico",
      description: "Tramo navegador ↔ Next grabado con CDP; ver el log del carril.",
    });
  });
});
