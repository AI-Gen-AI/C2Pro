/**
 * THE typed fixture of the B1 <-> F1 contract (ADR-034, PR #1382; fixed by the Orchestrator). Vitest and the
 * Playwright/MSW mocks all build from here, so no test invents a shape of its own:
 *
 * - HITL queue item of a B1 run: `item_data.review_mode === "SELECTIVE_PER_FINDING"`, `resumable: false`.
 * - HITL findings: every finding carries `alert_id` (alerts UUIDv5) and `finding_hash`;
 *   `decision_scope=PER_FINDING_TRUST_DECISION`, `final_approval=PER_FINDING`.
 * - Alerts: `alert_metadata` carries `finding_hash` and `hitl_review_row_id` (nullable), `document_revision_id`.
 * - `selective_reviews[]`: one entry per (document_id, document_revision_id), each current for its own document.
 * - Join HITL <-> Alertas only by `alert_id` / `finding_hash`, never by position or title.
 * - One decision path: POST /alerts/{alert_id}/review.
 *
 * ADR-034 Enmienda 1 (aceptación automática, `C2PRO_AUTO_ACCEPT_NON_GATED=1`):
 * - Alerts carry `acceptance_source: "AUTO_C2PRO" | "HUMAN"` (key absent when there is none) next to `approval_status`.
 *   A non-gated finding C2Pro accepted is `approval_status: "APPROVED"`, `status: "acknowledged"` and
 *   `acceptance_source: "AUTO_C2PRO"`; a person's override via POST /alerts/{id}/review turns it into HUMAN
 *   ("Confirmar") or REJECTED ("No procede", reason mandatory).
 * - Each `selective_reviews[]` entry has `counts: { confirmed_human, accepted_auto, dismissed, pending_decision }`.
 * - The coherence dashboard has `includes_auto_accepted` + `includes_auto_accepted_label` while the trusted projection
 *   holds C2Pro-accepted findings no person confirmed.
 */
export const B1_PROJECT = "proj_pilot_001";
export const B1_DOC = "22222222-2222-4222-8222-222222222222";
export const B1_REVISION = "33333333-3333-4333-8333-333333333333";
export const B1_OLD_REVISION = "44444444-4444-4444-8444-444444444444";
export const B1_QUOTE = "El Contratista responderá de los daños indirectos sin límite alguno";
export const B1_QUOTE_PAGE = 7;
export const B1_PAGE_COUNT = 30;

const SEVERITIES = ["critical", "high", "medium", "low"] as const;
const TYPES = ["RIESGO", "INCOHERENCIA", "AUSENCIA"] as const;
export const EPC_IDS = Array.from({ length: 20 }, (_, i) => `EPC-${String(i + 1).padStart(2, "0")}`);

export type CoverageStatus = "CON_RIESGO" | "AUSENTE" | "CUBIERTO" | "NO_EVALUADO";

export function coverageRows(overrides: Partial<Record<string, CoverageStatus>> = {}) {
  return EPC_IDS.map((id) => ({ epc_control_id: id, status: overrides[id] ?? "NO_EVALUADO" }));
}

export const B1_ROW = "11111111-1111-4111-8111-111111111111";
export const B1_DOC_2 = "55555555-5555-4555-8555-555555555555";
export const B1_REVISION_2 = "66666666-6666-4666-8666-666666666666";

export interface B1AlertMetadataDto {
  epc_control_id: string;
  finding_type: string;
  negotiation_ask: string;
  severity_proposed: string;
  severity_status: string;
  finding_hash: string;
  hitl_review_row_id: string | null;
  document_id: string;
  document_revision_id: string;
  document_filename: string;
  description: string;
  quotes: { text: string; page: number; status: string }[];
}

export interface SelectiveDecisionCountsDto {
  confirmed_human: number;
  accepted_auto: number;
  dismissed: number;
  pending_decision: number;
}

export interface SelectiveReviewDto {
  document_id: string;
  document_revision_id: string;
  finding_count: number;
  counts?: SelectiveDecisionCountsDto;
  control_coverage: { epc_control_id: string; status: CoverageStatus }[];
  coverage_status: "COMPLETE" | "COMPLETE_WITH_GAPS" | "UNKNOWN" | "LEGACY";
  page_count?: number;
  section_coverage?: { page_start: number; page_end: number; status: "EXAMINED" | "NOT_EXAMINED" }[];
}

function completeCoverage(): Pick<SelectiveReviewDto, "coverage_status" | "page_count" | "section_coverage"> {
  return {
    coverage_status: "COMPLETE",
    page_count: B1_PAGE_COUNT,
    section_coverage: [{ page_start: 1, page_end: B1_PAGE_COUNT, status: "EXAMINED" }],
  };
}

/** The alerts UUIDv5 stand-in: stable per finding index. */
export const alertIdOf = (i: number, prefix = "alert") => `${prefix}-${i}`;
export const findingHashOf = (i: number, prefix = "alert") => `hash-${prefix}-${i}`;

export function b1Alert(i: number, revision = B1_REVISION, doc = B1_DOC, prefix = "alert") {
  const severity = SEVERITIES[i % 4];
  const page = i === 0 ? B1_QUOTE_PAGE : (i % 30) + 1;
  return {
    id: alertIdOf(i, prefix),
    project_id: B1_PROJECT,
    tenant_id: "t1",
    rule_code: "GLOBAL_REVIEW",
    category: "contract",
    severity,
    severity_status: "PROPOSED_UNVALIDATED",
    severity_proposed: severity,
    approval_status: "PENDING",
    status: "open",
    message: `Hallazgo número ${i}`,
    created_at: "2026-12-08T09:30:00Z",
    alert_metadata: {
      epc_control_id: EPC_IDS[i % 20],
      finding_type: TYPES[i % 3],
      negotiation_ask: `Pedir cambio ${i}`,
      severity_proposed: severity,
      severity_status: "PROPOSED_UNVALIDATED",
      finding_hash: findingHashOf(i, prefix),
      hitl_review_row_id: B1_ROW,
      document_id: doc,
      document_revision_id: revision,
      document_filename: "contrato-epc.pdf",
      description: `Descripción del hallazgo ${i}. Segunda frase.`,
      quotes: [{ text: i === 0 ? B1_QUOTE : `Cita ${i} del contrato`, page, status: "VERIFIED_EXACT" }],
    },
  };
}

/**
 * A non-gated finding C2Pro accepted without a person (Enmienda 1): decided, active, and open to a human override.
 * Pass `source: "HUMAN"` for the same row after a person pressed "Confirmar".
 */
export function b1AutoAccepted(i: number, source: "AUTO_C2PRO" | "HUMAN" = "AUTO_C2PRO", revision = B1_REVISION, doc = B1_DOC, prefix = "alert") {
  const alert = b1Alert(i, revision, doc, prefix);
  return {
    ...alert,
    approval_status: "APPROVED",
    acceptance_source: source,
    status: "acknowledged",
    severity_status: "ASSESSED",
    alert_metadata: { ...alert.alert_metadata, hitl_review_row_id: null, severity_status: "ASSESSED" },
  };
}

/** The B1 list response: `selective_reviews` is the authority for the 20 controls and the finding count. */
export function b1List(count: number, coverage = coverageRows(), revision = B1_REVISION) {
  return {
    items: Array.from({ length: count }, (_, i) => b1Alert(i, revision)),
    total: count,
    selective_reviews: [{
      document_id: B1_DOC,
      document_revision_id: revision,
      finding_count: count,
      control_coverage: coverage,
      ...completeCoverage(),
    }] as SelectiveReviewDto[],
  };
}

/** Two contracts in one project: one `selective_reviews` entry each (alert ids are prefixed per document). */
export function b1ListTwoDocuments(countA: number, countB: number) {
  return {
    items: [
      ...Array.from({ length: countA }, (_, i) => b1Alert(i, B1_REVISION, B1_DOC, "a")),
      ...Array.from({ length: countB }, (_, i) => b1Alert(i, B1_REVISION_2, B1_DOC_2, "b")),
    ],
    total: countA + countB,
    selective_reviews: [
      { document_id: B1_DOC, document_revision_id: B1_REVISION, finding_count: countA, control_coverage: coverageRows({ "EPC-01": "CON_RIESGO" }), ...completeCoverage() },
      { document_id: B1_DOC_2, document_revision_id: B1_REVISION_2, finding_count: countB, control_coverage: coverageRows({ "EPC-02": "AUSENTE" }), ...completeCoverage() },
    ] as SelectiveReviewDto[],
  };
}

/** HITL queue item of a B1 run: no graph thread, so `resumable` is false and `review_mode` is the discriminant. */
export function hitlQueueItem() {
  return {
    item_id: "item-1", row_id: B1_ROW, item_type: "analysis", current_status: "PENDING_REVIEW_REQUIRED",
    confidence: 0.8, impact_level: "HIGH", created_at: "2026-12-08T09:30:00Z", resumable: false,
    sla_due_date: "2026-12-31T00:00:00Z",
    item_data: { review_mode: "SELECTIVE_PER_FINDING", document_id: B1_DOC, document_filename: "contrato-epc.pdf" },
  };
}

/** `GET /hitl/reviews/{row}/findings` of a B1 run: only the gated findings, each joined to its alert. */
export function hitlFindingsView(gated = [0]) {
  return {
    review_row_id: B1_ROW, artifact_id: "a", artifact_version: 1, artifact_hash: "a".repeat(64),
    document_revision_id: B1_REVISION, generation: 1, fencing_token: 1, ledger_revision: 0,
    decision_scope: "PER_FINDING_TRUST_DECISION", final_approval: "PER_FINDING",
    capabilities: { review_finding: true },
    findings: gated.map((i) => ({
      ordinal: i, source_item_id: `risk-sha256:${String(i).repeat(64)}`, finding_id: `f${i}`.padEnd(64, "0"),
      alert_id: alertIdOf(i), finding_hash: findingHashOf(i),
      risk: {
        title: i === 0 ? "Responsabilidad ilimitada" : `Hallazgo ${i}`, description: "Sin tope de responsabilidad.",
        category: "LEGAL", severity: "critical", epc_control_id: EPC_IDS[i % 20], finding_type: "RIESGO",
        negotiation_ask: "Pedir un tope", source_quote_status: "VERIFIED", source_quote: B1_QUOTE,
      },
      current: null, history: [],
    })),
  };
}
