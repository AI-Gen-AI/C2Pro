/**
 * Identidad real del usuario de prueba en el piloto.
 *
 * Solo lee: resuelve la sesión de Clerk por API (ticket), y pide /api/v1/auth/me con el token de
 * esa sesión. Sirve para responder con datos, no con suposiciones, a dos preguntas de operación:
 * qué id de Clerk tiene la identidad de prueba y qué UUID interno le provisionó la API en la base
 * del piloto. No imprime tokens ni contraseñas: solo identificadores.
 */
import { expect, test } from "@playwright/test";
import { signInWithClerk } from "./support/p0b-auth";

test("identidad del usuario de prueba en el piloto", async ({ page }) => {
  test.setTimeout(240_000);
  // El mismo preámbulo que usa el recorrido: token de pruebas + ticket de Clerk por API.
  await signInWithClerk(page);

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

  const memberships = await page.evaluate(() => {
    const list = window.Clerk?.user?.organizationMemberships ?? [];
    return list.map((membership) => ({
      organizationId: membership.organization?.id ?? "",
      name: membership.organization?.name ?? "",
    }));
  });

  // Inventario del tenant: qué proyectos hay y cuáles tienen WBS y plan de compras con datos.
  const inventory = await page.evaluate(async () => {
    const token = await window.Clerk?.session?.getToken();
    const headers = { Authorization: `Bearer ${token ?? ""}` };
    const get = async (path: string) => {
      const response = await fetch(path, { headers });
      let body: any = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      return { status: response.status, body };
    };
    const listed = await get("/api/v1/projects");
    const rows = (listed.body?.items ?? listed.body?.projects ?? []) as { id?: string; name?: string }[];
    const projects = [] as unknown[];
    for (const row of rows.slice(0, 10)) {
      if (!row.id) continue;
      const wbs = await get(`/api/v1/projects/${row.id}/wbs`);
      const plan = await get(`/api/v1/projects/${row.id}/procurement-plan`);
      const wbsItems = (wbs.body?.items ?? []) as unknown[];
      const packages = (plan.body?.packages ?? plan.body?.items ?? []) as unknown[];
      projects.push({
        id: row.id,
        name: row.name ?? "",
        wbsStatus: wbs.status,
        wbsItems: wbsItems.length,
        planStatus: plan.status,
        planPackages: packages.length,
      });
    }
    return { projectsStatus: listed.status, projects };
  });

  console.log(`IDENTIDAD_PILOTO ${JSON.stringify({ clerkUserId, email, orgId, memberships, me })}`);
  console.log(`INVENTARIO_PILOTO ${JSON.stringify(inventory)}`);
  expect(clerkUserId, "la sesión debe tener usuario de Clerk").toMatch(/^user_/);
  expect(me.status, "la API del piloto debe reconocer la sesión").toBe(200);
});
