/**
 * Test Suite ID: TS-E2E-COH-V1-09
 * Coverage: Coherence v1 null-score banner and v1 score recovery journey.
 */
import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import path from "node:path";

const screenshotDir = path.resolve(process.cwd(), "../../blackboard/coh-v1/screenshots");

test("contract-only audit shows AUDIT_INCOMPLETE then full triplet unlocks v1 score", async ({
  page,
}) => {
  mkdirSync(screenshotDir, { recursive: true });

  await page.goto("/demo/coherence-v1?qa=1");

  // No computable index: ONE card says what Coherencia does and what is missing (no empty index tables).
  await expect(page.getByTestId("coherence-not-ready")).toBeVisible();
  await expect(
    page.getByText("Compara el contrato, el presupuesto y el cronograma para detectar posibles discrepancias de alcance, costes y plazos."),
  ).toBeVisible();
  await expect(page.getByTestId("coherence-next-step")).toContainText("sube el presupuesto y el cronograma");
  await expect(page.getByTestId("exposure-panel")).toHaveCount(0);
  // F5: contract only means ONLY the not-ready card: no tiles, no 0/100, no English labels.
  await expect(page.getByText("Sin datos")).toHaveCount(0);
  await expect(page.getByText(/\b0\/100\b/)).toHaveCount(0);
  await expect(page.getByText(/Critical|Scope|Budget/)).toHaveCount(0);
  await page.screenshot({
    fullPage: true,
    path: path.join(screenshotDir, "phase9-audit-incomplete.png"),
  });

  await page
    .getByRole("button", { name: /copiar mensaje: falta la evidencia de cronograma y presupuesto/i })
    .click();
  await expect(page.getByText(/^copiado$/i)).toBeVisible();
  await page.screenshot({
    fullPage: true,
    path: path.join(screenshotDir, "phase9-alert-copy.png"),
  });

  await page.getByRole("button", { name: /ver fila histórica v0/i }).click();
  // ADR-009 Phase F canonicalizes score_version: legacy v0/v1 values both
  // render the same "Índice de coherencia v1" badge until the DB backfill lands.
  await expect(page.getByLabel(/índice de coherencia v1/i)).toBeVisible();
  await page.screenshot({
    fullPage: true,
    path: path.join(screenshotDir, "phase9-v0-historical.png"),
  });

  await page.getByRole("button", { name: /añadir cronograma y presupuesto/i }).click();

  await expect(page.getByText(/el índice de coherencia v1 está activo/i).first()).toBeVisible();
  await expect(page.getByLabel(/índice de coherencia v1/i)).toBeVisible();
  await expect(page.getByText(/82/)).toBeVisible();
  await expect(page.getByTestId("coherence-not-ready")).toHaveCount(0);
  await page.screenshot({
    fullPage: true,
    path: path.join(screenshotDir, "phase9-v1-fresh.png"),
  });
  await expect(page.getByRole("region", { name: /previsualización del correo/i })).toBeVisible();
  await page.screenshot({
    fullPage: true,
    path: path.join(screenshotDir, "phase9-email-template-preview.png"),
  });
});
