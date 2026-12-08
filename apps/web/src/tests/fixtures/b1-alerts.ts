/**
 * B1 (ADR-034, PR #1382) alert-list payloads for the pilot surface: shared by the Vitest chain test and the
 * Playwright spec so both exercise the same wire shape (`selective_reviews[]` + `alert_metadata`).
 */
export const B1_PROJECT = "proj_pilot_001";
export const B1_DOC = "22222222-2222-4222-8222-222222222222";
export const B1_REVISION = "33333333-3333-4333-8333-333333333333";
export const B1_OLD_REVISION = "44444444-4444-4444-8444-444444444444";
export const B1_QUOTE = "El Contratista responderá de los daños indirectos sin límite alguno";
export const B1_QUOTE_PAGE = 7;

const SEVERITIES = ["critical", "high", "medium", "low"] as const;
const TYPES = ["RIESGO", "INCOHERENCIA", "AUSENCIA"] as const;
export const EPC_IDS = Array.from({ length: 20 }, (_, i) => `EPC-${String(i + 1).padStart(2, "0")}`);

export type CoverageStatus = "CON_RIESGO" | "AUSENTE" | "CUBIERTO" | "NO_EVALUADO";

export function coverageRows(overrides: Partial<Record<string, CoverageStatus>> = {}) {
  return EPC_IDS.map((id) => ({ epc_control_id: id, status: overrides[id] ?? "NO_EVALUADO" }));
}

export function b1Alert(i: number, revision = B1_REVISION) {
  const severity = SEVERITIES[i % 4];
  const page = i === 0 ? B1_QUOTE_PAGE : (i % 30) + 1;
  return {
    id: `alert-${i}`,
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
      finding_hash: `hash-${i}`,
      document_id: B1_DOC,
      document_revision_id: revision,
      document_filename: "contrato-epc.pdf",
      description: `Descripción del hallazgo ${i}. Segunda frase.`,
      quotes: [{ text: i === 0 ? B1_QUOTE : `Cita ${i} del contrato`, page, status: "VERIFIED_EXACT" }],
    },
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
    }],
  };
}
