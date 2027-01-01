/**
 * Diagnóstico: en qué paso se queda la guía de la primera sesión en el piloto.
 *
 * No afirma nada ni sustituye capturas: escribe en el log el progreso de la guía, el estado de
 * cada paso, las filas de documentos con sus distintivos y lo que publica la API de alertas del
 * proyecto. Sirve para decidir con datos si las capturas 02 y 06 son reproducibles o si hay que
 * declararlas no reproducibles por un defecto del pipeline.
 */
import path from "node:path";

import { expect, test } from "@playwright/test";

import { signInWithClerk } from "./support/p0b-auth";

const OUT_DIR = path.join(process.cwd(), "capturas-primera-sesion");
const PROJECT_ID = process.env.PILOT_CAPTURE_PROJECT_ID?.trim() ?? "";

test("diagnóstico del paso de la guía en el piloto", async ({ browser, baseURL }) => {
  test.setTimeout(600_000);
  expect(PROJECT_ID, "hace falta PILOT_CAPTURE_PROJECT_ID").not.toBe("");
  const site = baseURL ?? "https://c2pro-jv1-uat-aigen.vercel.app";
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    baseURL: site,
    locale: "es-ES",
    timezoneId: "Europe/Madrid",
  });
  const page = await context.newPage();
  await signInWithClerk(page);
  await page.goto(`/projects/${PROJECT_ID}/documents`);
  await expect(page.getByTestId("documents-page")).toBeVisible({ timeout: 120_000 });
  await expect(page.getByTestId(/^document-row-/).first()).toBeVisible({ timeout: 120_000 });
  await page.waitForTimeout(3_000);

  const filas = await page.evaluate(() =>
    Array.from(document.querySelectorAll('[data-testid^="document-row-"]')).map((row) => ({
      nombre: row.querySelector('[data-testid="document-name"]')?.textContent?.trim() ?? "?",
      estados: Array.from(row.querySelectorAll('[data-testid="document-status-badge"]')).map(
        (badge) => badge.textContent?.trim() ?? "",
      ),
    })),
  );
  console.log(`DIAGNOSTICO_FILAS ${JSON.stringify(filas)}`);

  if ((await page.getByTestId("buyer-first-session").count()) > 0) {
    const progreso = (await page.getByTestId("first-session-progress").innerText()).trim();
    console.log(`DIAGNOSTICO_PROGRESO ${progreso}`);
    const pasos = await page.evaluate(() =>
      Array.from(document.querySelectorAll('[data-testid^="first-session-step-"]')).map((step) => ({
        paso: step.getAttribute("data-testid"),
        estado: step.getAttribute("data-state"),
        texto: (step.textContent ?? "").trim().slice(0, 120),
      })),
    );
    console.log(`DIAGNOSTICO_PASOS ${JSON.stringify(pasos)}`);
  } else {
    console.log("DIAGNOSTICO_PROGRESO sin guía de primera sesión visible");
  }

  const alertas = await page.evaluate(async (id) => {
    const token = await window.Clerk?.session?.getToken();
    const response = await fetch(`/api/v1/alerts/projects/${id}`, {
      headers: { Authorization: `Bearer ${token ?? ""}` },
    });
    const body: any = await response.json().catch(() => null);
    return {
      status: response.status,
      claves: body && typeof body === "object" ? Object.keys(body) : [],
      selectivas: (body?.selective_reviews ?? []).length,
      alertas: (body?.alerts ?? body?.items ?? []).length,
    };
  }, PROJECT_ID);
  console.log(`DIAGNOSTICO_ALERTAS ${JSON.stringify(alertas)}`);

  await page.screenshot({ path: path.join(OUT_DIR, "08-diagnostico-guia-escritorio.png"), fullPage: true });
  await context.close();
});
