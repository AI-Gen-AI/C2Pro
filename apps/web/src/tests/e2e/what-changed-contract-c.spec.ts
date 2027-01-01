import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import type { ChangeDetailResponse } from "@/lib/api/generated/models/changeDetailResponse";
import type { RevisionStatus } from "@/lib/api/generated/models/revisionStatus";

const project = "00000000-0000-4000-8000-000000000001";
const document = "00000000-0000-4000-8000-000000000002";
const revisionA = "00000000-0000-4000-8000-000000000003";
const revisionC = "00000000-0000-4000-8000-000000000004";
const event = "00000000-0000-4000-8000-000000000005";

const source = (filename: string) =>
  readFileSync(new URL(`./test-data/pj01/${filename}`, import.meta.url), "utf8");

type FixtureChange = { key: string; anchor: string } & (
  | { change_type: "modified"; before_text: string; after_text: string }
  | { change_type: "added"; before_text: null; after_text: string }
  | { change_type: "removed"; before_text: string; after_text: null }
);
const manifest = JSON.parse(source("contract-c.manifest.json")) as {
  derived_from: string;
  revision_number: number;
  files: { pdf: string; source_text: string };
  expected_revision_change: { change_cause: "BUSINESS_STATE_CHANGED"; changes: FixtureChange[] };
};

function articles(text: string): Map<string, string> {
  return new Map(text.trim().split(/\r?\n\r?\n/).map((block) => [
    /^(\d+)\. - /.exec(block)?.[1] ?? "0", block.replace(/\r\n/g, "\n"),
  ]));
}

const labels: Record<FixtureChange["change_type"], string> = {
  modified: "Cláusula modificada",
  added: "Cláusula añadida",
  removed: "Cláusula eliminada",
};

// Mock the domain API, not the app routes or their HTML. Live ingestion, the matcher and
// the approval flow are covered by the separate pilot procedure, not by this spec.
test("¿Qué cambió? muestra el precio, la fecha, el alta y la baja en Contrato C", async ({ page }) => {
  const old = articles(source(manifest.derived_from));
  const revised = articles(source(manifest.files.source_text));
  const { changes, change_cause } = manifest.expected_revision_change;

  // Guard the mock input: the real fixture differs only in these four articles.
  const changedAnchors = [...new Set([...old.keys(), ...revised.keys()])]
    .filter((anchor) => old.get(anchor) !== revised.get(anchor));
  expect(changedAnchors).toEqual(changes.map(({ anchor }) => anchor));
  const snapshot = (block?: string) => block ? {
    full_text: block,
    extracted_entities: { evidence_location: { page_number: 1 } },
  } : null;

  const beforeStatus: RevisionStatus = {
    status: "available", revision_id: revisionA, rev_no: 1,
    trust_state: "trusted", is_current: true, current_basis: "trusted",
  };
  const afterStatus: RevisionStatus = {
    status: "available", revision_id: revisionC, rev_no: manifest.revision_number,
    trust_state: "proposed", is_current: false, current_basis: "trusted",
  };
  const timelineItem = {
    event_id: event, event_type: "revision.changed", occurred_at: "2026-01-01T12:00:00Z",
    state: "ready", change_cause, confidence: 1, matcher_status: "current", effective: true,
    document_id: document, provenance: { source_revision_id: revisionA, target_revision_id: revisionC },
  } satisfies ChangeDetailResponse;
  const details = {
    ...timelineItem,
    changes: changes.map(({ anchor, change_type, before_text, after_text }) => {
      const before = old.get(anchor);
      const after = revised.get(anchor);
      if (change_type === "modified") {
        expect(before).toContain(before_text);
        expect(before?.replace(before_text, after_text)).toBe(after);
      } else if (change_type === "added") {
        expect(before).toBeUndefined();
        expect(after).toBe(after_text);
      } else {
        expect(before).toContain(before_text);
        expect(after).toBeUndefined();
      }
      return {
        anchor, change_type, before: snapshot(before), after: snapshot(after),
        evidence_refs: [
          ...(before ? [{ source: "contract_clause", locator: `clause_code=old-${anchor};source_label=${anchor}` }] : []),
          ...(after ? [{ source: "contract_clause", locator: `clause_code=new-${anchor};source_label=${anchor}` }] : []),
        ],
      };
    }),
    revision_status: afterStatus,
  } satisfies ChangeDetailResponse;

  const detailPath = `/projects/${project}/documents/${document}/changes/${revisionC}`;
  const routes: Record<string, unknown> = {
    [`/projects/${project}`]: { id: project, name: "Piloto PJ-01", status: "active" },
    [`/projects/${project}/documents`]: {
      items: [{ id: document, project_id: project, document_type: "contract", filename: manifest.files.pdf }],
      total: 1,
    },
    [`/documents/${document}/revisions`]: [beforeStatus, afterStatus],
    [`/projects/${project}/timeline`]: { items: [timelineItem], next_cursor: null },
    [detailPath]: details,
  };
  const detailRequests: string[] = [];
  await page.route(/\/api(?:\/v1)?\//, async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^\/api(?:\/v1)?/, "").replace(/\/$/, "");
    if (route.request().method() !== "GET" || !Object.hasOwn(routes, path)) {
      return route.fulfill({ status: 404, json: { detail: "Outside the Contract C test fixture" } });
    }
    if (path === detailPath) detailRequests.push(path);
    return route.fulfill({ json: routes[path] });
  });

  await page.goto(`/projects/${project}/schedule/changes`);
  const item = page.getByTestId(`change-item-${event}`);
  await expect(item.getByRole("heading", { name: manifest.files.pdf })).toBeVisible();
  await expect(item.getByText("Contrato · v2 frente a v1")).toBeVisible();
  await expect(item.getByText("Hay cambios", { exact: true })).toBeVisible();
  await item.getByRole("link", { name: "Ver antes, después y alertas" }).click();

  await expect(page).toHaveURL(new RegExp(`/changes/${document}/${revisionC}$`));
  const detail = page.getByTestId("change-detail-page");
  await expect(detail.getByRole("heading", { name: "Detalle del cambio" })).toBeVisible();
  await expect(detail.getByText("Hay cambios en el contenido", { exact: false })).toBeVisible();
  await expect(detail.getByTestId("revision-trust")).toHaveText("Pendiente de aprobación: sigue vigente la versión aprobada anterior");
  const cards = detail.getByTestId(/^change-\d+$/);
  await expect(cards).toHaveCount(4);
  for (const { anchor, change_type, before_text, after_text } of changes) {
    const card = cards.filter({ hasText: new RegExp(`Cláusula ${anchor}(?!\\d)`) });
    await expect(card.getByTestId(/^change-type-/)).toHaveText(labels[change_type]);
    await expect(card.getByTestId(/^change-page-/)).toHaveText("Página 1");
    const before = card.locator("section").filter({ has: page.getByRole("heading", { name: "Antes", exact: true }) });
    const after = card.locator("section").filter({ has: page.getByRole("heading", { name: "Después", exact: true }) });
    await expect(before).toContainText(before_text ?? "No existía en la versión anterior");
    await expect(after).toContainText(after_text ?? "Eliminada en esta versión");
    const evidence = card.getByText(/contract_clause:/);
    for (const [side, quote] of [["old", before_text], ["new", after_text]] as const) {
      const locator = `clause_code=${side}-${anchor};source_label=${anchor}`;
      if (quote) await expect(evidence).toContainText(locator);
      else await expect(evidence).not.toContainText(locator);
    }
  }
  expect(detailRequests).toContain(detailPath);
});
