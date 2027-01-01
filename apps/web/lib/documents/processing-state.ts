import type { DocumentInfo } from "@/types/document";

const TERMINAL_LIFECYCLES = new Set([
  "review_required",
  "failed_retryable",
  "needs_changes",
  "analyzed",
  "error",
]);

export function isDocumentProcessingInFlight(
  document: Pick<DocumentInfo, "status" | "lifecycleStatus" | "retryInProgress">,
): boolean {
  if (document.status === "stored_for_review") return false;
  if (document.retryInProgress) return true;
  if (TERMINAL_LIFECYCLES.has(String(document.lifecycleStatus ?? "").toLowerCase())) {
    return false;
  }
  return ["uploaded", "queued", "processing"].includes(
    String(document.status ?? "").toLowerCase(),
  );
}
