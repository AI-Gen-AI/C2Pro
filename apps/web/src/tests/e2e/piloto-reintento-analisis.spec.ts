/**
 * Un reintento del análisis del contrato en el piloto, para descartar que el fallo sea transitorio.
 *
 * No afirma nada sobre el resultado: pulsa «Reintentar el procesamiento» y deja escrito en el log
 * en qué estado queda el documento tras esperar. Si vuelve a fallar, es un defecto del piloto; si
 * termina bien, el fallo era transitorio.
 */
import { expect, test, type Page } from "@playwright/test";

import { signInWithClerk } from "./support/p0b-auth";

const PROJECT_ID = process.env.PILOT_CAPTURE_PROJECT_ID?.trim() ?? "";
const DOCUMENT = process.env.PILOT_RETRY_DOCUMENT?.trim() || "triplet-contract.docx";

function row(page: Page, filename: string) {
  return page
    .getByTestId(/^document-row-/)
    .filter({ has: page.getByTestId("document-name").filter({ hasText: filename }) });
}

test("reintenta el análisis del contrato en el piloto", async ({ page }) => {
  test.setTimeout(1_500_000);
  expect(PROJECT_ID, "hace falta PILOT_CAPTURE_PROJECT_ID").not.toBe("");
  await signInWithClerk(page);
  await page.goto(`/projects/${PROJECT_ID}/documents`);
  await expect(page.getByTestId("documents-page")).toBeVisible({ timeout: 120_000 });

  // La tabla tarda en poblarse: sin esta espera se mira una lista vacía y no se encuentra nada.
  await expect(page.getByTestId(/^document-row-/).first()).toBeVisible({ timeout: 120_000 });
  await page.waitForTimeout(2_000);
  const filas = await page.getByTestId(/^document-row-/).count();
  const estadosPrevios = await row(page, DOCUMENT).getByTestId("document-status-badge").allInnerTexts();
  console.log(`REINTENTO_PILOTO filas=${filas} estados=${estadosPrevios.join(" | ") || "sin fila del contrato"}`);

  const retry = page.getByRole("button", { name: new RegExp(`Reintentar el procesamiento de ${DOCUMENT}`, "i") });
  if ((await retry.count()) === 0) {
    const estados = await row(page, DOCUMENT).getByTestId("document-status-badge").allInnerTexts();
    console.log(`REINTENTO_PILOTO sin botón de reintento; estados actuales: ${estados.join(" | ")}`);
    return;
  }
  await retry.first().click();
  console.log("REINTENTO_PILOTO pulsado");

  const inicio = Date.now();
  let estados: string[] = [];
  while (Date.now() - inicio < 1_500_000) {
    await page.waitForTimeout(15_000);
    estados = await row(page, DOCUMENT).getByTestId("document-status-badge").allInnerTexts();
    const listo = estados.some((text) => /analy|analiz|procesad|revisi/i.test(text) && !/no se pudo|error/i.test(text));
    if (listo) break;
  }
  await page.screenshot({ path: "capturas-primera-sesion/07-piloto-reintento.png", fullPage: true });
  console.log(`REINTENTO_PILOTO estados finales: ${estados.join(" | ") || "sin filas"}`);
});
