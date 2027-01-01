/**
 * Identidad real del usuario de prueba en el piloto.
 *
 * Solo lee: resuelve la sesión de Clerk por API (ticket), y pide /api/v1/auth/me con el token de
 * esa sesión. Sirve para responder con datos, no con suposiciones, a dos preguntas de operación:
 * qué id de Clerk tiene la identidad de prueba y qué UUID interno le provisionó la API en la base
 * del piloto. No imprime tokens ni contraseñas: solo identificadores.
 */
import { expect, test } from "@playwright/test";
import { clerk } from "@clerk/testing/playwright";

test("identidad del usuario de prueba en el piloto", async ({ page }) => {
  test.setTimeout(240_000);
  await page.goto("/");
  await clerk.loaded({ page });
  await clerk.signIn({
    page,
    emailAddress: process.env.E2E_CLERK_USER_EMAIL ?? "testuser@c2pro.com",
  });
  await page.waitForFunction(() => Boolean(window.Clerk?.session), undefined, { timeout: 90_000 });

  const clerkUserId = await page.evaluate(() => window.Clerk?.user?.id ?? "");
  const email = await page.evaluate(
    () => window.Clerk?.user?.primaryEmailAddress?.emailAddress ?? "",
  );
  const orgId = await page.evaluate(() => window.Clerk?.organization?.id ?? "");
  const me = await page.evaluate(async () => {
    const token = await window.Clerk?.session?.getToken();
    const response = await fetch("/api/v1/auth/me", {
      headers: { Authorization: `Bearer ${token ?? ""}` },
    });
    let body: unknown = null;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    return { status: response.status, body };
  });

  console.log(`IDENTIDAD_PILOTO ${JSON.stringify({ clerkUserId, email, orgId, me })}`);
  expect(clerkUserId, "la sesión debe tener usuario de Clerk").toMatch(/^user_/);
  expect(me.status, "la API del piloto debe reconocer la sesión").toBe(200);
});
