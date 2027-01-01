import { expect, type Page, type Response } from "@playwright/test";

import { approveWithHttpResponse } from "../../support/p0b-hitl-http-retry";

interface ReviewQueueItem {
  item_id?: string;
  row_id?: string | null;
  current_status?: string;
  item_data?: { document_id?: string; thread_id?: string };
}

const ACTIVE_REVIEW_STATUSES = new Set([
  "PENDING_REVIEW_REQUIRED",
  "PENDING_REVIEW_CONDITIONAL",
  "ESCALATED",
]);

/**
 * Exercise the existing granular review UI for one known synthetic N4 finding.
 * This is a scripted CI decision, not evidence of model quality or a pilot approval.
 * The queue and final POST remain real and are bound to the document, generation and row.
 */
export async function approveSyntheticReviewThroughUi(
  page: Page,
  options: {
    projectId: string;
    documentId: string;
    expectedGeneration: number;
    openReview: () => Promise<void>;
    beforeFinalApproval?: () => Promise<void>;
  },
): Promise<Response> {
  if (process.env.C2PRO_AI_MOCK !== "1") {
    throw new Error("SYNTHETIC_REVIEW_REQUIRES_MOCK_AI");
  }

  const queueResponse = page.waitForResponse(
    (response) => {
      const url = new URL(response.url());
      return (
        response.request().method() === "GET" &&
        response.status() === 200 &&
        /^\/api(?:\/v1)?\/hitl\/queue\/?$/.test(url.pathname) &&
        url.searchParams.get("project_id") === options.projectId
      );
    },
    { timeout: 30_000 },
  );
  await options.openReview();
  await expect(page.getByTestId("review-page")).toBeVisible({
    timeout: 30_000,
  });
  const queue = (await (await queueResponse).json()) as {
    items?: ReviewQueueItem[];
  };
  const requestedItemId = new URL(page.url()).searchParams.get("itemId");
  expect(
    requestedItemId,
    "the document CTA must select a review item",
  ).toBeTruthy();

  const rows = (queue.items ?? []).filter(
    (item) =>
      item.item_id === requestedItemId &&
      item.item_data?.document_id === options.documentId &&
      Number(item.item_data?.thread_id?.match(/:g(\d+):/)?.[1] ?? NaN) ===
        options.expectedGeneration &&
      ACTIVE_REVIEW_STATUSES.has(item.current_status ?? ""),
  );
  expect(
    rows,
    "exactly one active canonical row for the requested document generation",
  ).toHaveLength(1);
  const item = rows[0];
  if (!item?.item_id || !item.row_id) {
    throw new Error("SYNTHETIC_REVIEW_EXACT_ROW_UNAVAILABLE");
  }
  const itemId = item.item_id;
  const rowId = item.row_id;
  const findingsId = "review-findings-" + rowId;
  const card = page.getByTestId("review-item-" + itemId).filter({
    has: page.getByTestId(findingsId),
  });
  await expect(card).toHaveCount(1, { timeout: 30_000 });
  await expect(card).toBeVisible({ timeout: 30_000 });
  const findings = card.getByTestId(findingsId);
  await expect(findings).toBeVisible({ timeout: 30_000 });
  await expect(
    findings.getByText("1 hallazgo en este análisis", { exact: true }),
  ).toBeVisible();
  await expect(findings.getByTestId("finding-quote-0")).toBeVisible();

  const reviewed = findings.getByTestId("finding-source-reviewed-0");
  const confirmFinding = findings.getByTestId("finding-action-0-CONFIRMED");
  await expect(confirmFinding).toHaveText("Confirmar hallazgo");
  await expect(confirmFinding).toBeDisabled();
  const evidence = findings.getByTestId("finding-evidence-badge-0");
  await expect(evidence).toContainText(
    "Cita encontrada en el texto · página por confirmar",
  );
  await expect(evidence).toHaveAttribute(
    "title",
    /no se ha comprobado de forma independiente en el PDF original/,
  );
  await expect(reviewed).toBeEnabled();
  await reviewed.check();
  await expect(confirmFinding).toBeEnabled();
  await confirmFinding.click();
  const progress = card.getByTestId("review-findings-progress-" + rowId);
  await expect(progress).toContainText("1/1 confirmados.", { timeout: 30_000 });
  await expect(progress).toContainText(
    "1/1 con evidencia válida para confirmar.",
    { timeout: 30_000 },
  );

  const approve = card.getByTestId("approve-" + itemId);
  await expect(approve).toHaveText("Cerrar revisión y aprobar análisis");
  await expect(approve).toBeEnabled({ timeout: 30_000 });
  await options.beforeFinalApproval?.();
  await approve.click();
  const dialog = page.getByRole("dialog", {
    name: "Cerrar revisión y aprobar análisis",
    exact: true,
  });
  await expect(dialog).toBeVisible();
  const confirm = dialog.getByRole("button", { name: /confirmar aprobación/i });
  const receipt: { response: Response | null } = { response: null };
  await approveWithHttpResponse(
    {
      now: () => Date.now(),
      submitOnce: async (exactRowId, remaining) => {
        const [response] = await Promise.all([
          page.waitForResponse(
            (candidate) =>
              candidate.request().method() === "POST" &&
              new URL(candidate.url()).pathname.replace(/\/$/, "") ===
                "/api/hitl/queue/" +
                  encodeURIComponent(exactRowId) +
                  "/approve",
            { timeout: remaining },
          ),
          confirm.click({ timeout: remaining }),
        ]);
        receipt.response = response;
        return response;
      },
      waitUntilReady: async (remaining) => {
        await expect(confirm).toBeEnabled({ timeout: remaining });
      },
      delay: (ms) => page.waitForTimeout(ms),
      confirmed: async (remaining) => {
        await expect(dialog).toBeHidden({ timeout: remaining });
      },
    },
    itemId,
    rowId,
    Date.now() + 120_000,
  );
  if (!receipt.response)
    throw new Error("SYNTHETIC_REVIEW_APPROVAL_RECEIPT_MISSING");
  return receipt.response;
}
