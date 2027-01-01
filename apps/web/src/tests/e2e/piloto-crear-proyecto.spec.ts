/**
 * Crea el proyecto del recorrido en el piloto y escribe su id en el log.
 *
 * No sube nada: en el piloto la autorización de IA es POR PROYECTO y un proyecto recién creado
 * nace bloqueado, así que primero se crea, se pide la atestación para ESE id y solo después se
 * suben los documentos y se capturan los estados 02 y 06.
 */
import { expect, test } from "@playwright/test";

import { openProjects, signInWithClerk } from "./support/p0b-auth";

const runTag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`.toUpperCase();

test("crea el proyecto del recorrido en el piloto", async ({ page }) => {
  test.setTimeout(600_000);
  await signInWithClerk(page);
  await openProjects(page);
  await page.goto("/projects/new");
  await expect(page).toHaveURL(/\/projects\?create=1/, { timeout: 30_000 });
  const wizard = page.getByRole("dialog", { name: "Crear proyecto" });
  await expect(wizard, "el asistente de creación debe abrirse").toBeVisible();
  const nombre = `Recorrido PDF ${runTag}`;
  await wizard.getByTestId("project-name-input").fill(nombre);
  await wizard.getByTestId("project-code-input").fill(`RP${runTag}`);
  await wizard.getByTestId("project-type-select").selectOption("building");
  await wizard.getByRole("button", { name: "Siguiente paso" }).click();
  await wizard.getByTestId("client-name-input").fill("Cliente sintético del recorrido");
  await wizard.getByTestId("currency-select").selectOption("EUR");
  await wizard.getByRole("button", { name: "Revisar proyecto" }).click();
  await expect(wizard.getByTestId("review-name")).toHaveText(nombre);
  await wizard.getByRole("button", { name: "Crear proyecto", exact: true }).click();
  await expect(page).toHaveURL(/\/projects\/[0-9a-f-]{36}\/documents/, { timeout: 120_000 });
  const projectId = page.url().match(/\/projects\/([0-9a-f-]{36})/)?.[1] ?? "";
  expect(projectId, "el proyecto nuevo debe tener id").not.toBe("");
  console.log(`PROYECTO_PILOTO_NUEVO id=${projectId} nombre=${nombre}`);
  await page.screenshot({ path: "capturas-primera-sesion/09-proyecto-nuevo-piloto.png", fullPage: true });
});
