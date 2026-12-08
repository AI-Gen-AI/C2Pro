/**
 * B1 / ADR-034 per-finding trust decisions, typed locally.
 *
 * The generated `ReviewFindingsResponse` only knows the legacy literals (`PROVISIONAL_REVIEWER_INTENT`,
 * `SEPARATE_ACT`) because `schema/api.json` has not been regenerated for B1 (PR #1382 does not change it). A selective
 * run answers `decision_scope=PER_FINDING_TRUST_DECISION` and `final_approval=PER_FINDING`: every confirm/dismiss is
 * the decision on that finding and there is no whole-analysis approval or derived candidate.
 */
export interface SelectiveScopeFields {
  decision_scope?: string | null;
  final_approval?: string | null;
}

export function isSelectiveRun(view: object | null | undefined): boolean {
  if (!view) return false;
  const { decision_scope: scope, final_approval: approval } = view as SelectiveScopeFields;
  return scope === "PER_FINDING_TRUST_DECISION" || approval === "PER_FINDING";
}

/** Value of `item_data.review_mode` the backend sets on a B1 HITL queue item (contract fixed by the Orchestrator). */
export const SELECTIVE_REVIEW_MODE = "SELECTIVE_PER_FINDING";

/**
 * A queue item of a B1 run. In this mode `resumable` is ignored: B1 rows have no graph thread (resumable=false), the
 * per-finding panel is mounted anyway and the whole-analysis approve/reject is never rendered.
 */
export function isSelectiveItem(item: { item_data?: unknown } | null | undefined): boolean {
  const data = item?.item_data;
  return Boolean(data && typeof data === "object" &&
    (data as Record<string, unknown>).review_mode === SELECTIVE_REVIEW_MODE);
}
