/** S5: per-finding decisions are provisional, attributed server-side, and echo the server's own pins. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { englishFindings } from "@/src/tests/english-sweep";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AxiosError } from "axios";
import { beforeEach, describe, expect, it, vi } from "vitest";
import epcEnglish from "../../../../../evals/fixtures/b12/epc-en.json";
import { ReviewFindingsPanel } from "./ReviewFindingsPanel";
import { reviewFindingsKey } from "./useReviewCapabilities";

const { list, record, derive, auth, reviewAlert } = vi.hoisted(() => ({
  reviewAlert: vi.fn(),
  list: vi.fn(),
  record: vi.fn(),
  derive: vi.fn(),
  auth: { orgId: "o", userId: "u", isLoaded: true },
}));
vi.mock("@/lib/api/generated/alerts/alerts", () => ({
  reviewAlertApiV1AlertsAlertIdReviewPost: (...args: unknown[]) => reviewAlert(...args),
  getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey: (id: string) => ["alerts", id],
}));
vi.mock("@clerk/nextjs", () => ({ useAuth: () => auth }));
vi.mock("@/lib/api/generated/hitl-findings/hitl-findings", () => ({
  listReviewFindingsApiV1HitlReviewsReviewRowIdFindingsGet: (...args: unknown[]) => list(...args),
  recordFindingDecisionApiV1HitlReviewsReviewRowIdFindingsDecisionsPost: (...args: unknown[]) => record(...args),
  deriveCandidateApiV1HitlReviewsReviewRowIdDerivedCandidatePost: (...args: unknown[]) => derive(...args),
}));

const ROW = "row-1";
const finding = (ordinal: number, over: object = {}) => ({
  ordinal,
  source_item_id: `risk-sha256:${String(ordinal).repeat(64)}`,
  finding_id: `f${ordinal}`.padEnd(64, "0"),
  risk: {
    title: `Risk ${ordinal}`, description: `Description ${ordinal}`, category: "TIME", severity: "high",
    source_quote_status: "VERIFIED",
    source_quote: `Contract clause ${ordinal}: Contractor must comply with the agreed milestone.`,
  },
  current: null,
  history: [],
  ...over,
});
const view = (over: object = {}) => ({
  review_row_id: ROW,
  artifact_id: "123e4567-e89b-42d3-a456-426614174001",
  artifact_version: 2,
  artifact_hash: "a".repeat(64),
  document_revision_id: "123e4567-e89b-42d3-a456-426614174002",
  generation: 3,
  fencing_token: 10,
  ledger_revision: 0,
  findings: [finding(0), finding(1)],
  decision_scope: "PROVISIONAL_REVIEWER_INTENT",
  final_approval: "SEPARATE_ACT",
  ...over,
});

async function acknowledgeQuote(ordinal = 0) {
  const checkbox = await screen.findByTestId(`finding-source-reviewed-${ordinal}`);
  await waitFor(() => expect(checkbox).toBeEnabled());
  if (!("checked" in checkbox && checkbox.checked)) await userEvent.click(checkbox);
}

function renderPanel(onReadinessChange?: (ready: boolean) => void, onScopeChange?: (selective: boolean) => void) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ReviewFindingsPanel reviewRowId={ROW} onReadinessChange={onReadinessChange} onScopeChange={onScopeChange} />
    </QueryClientProvider>,
  );
}

describe("ReviewFindingsPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    list.mockResolvedValue(view());
    record.mockResolvedValue({ event_id: "e", ledger_revision: 1, replayed: false });
  });

  it("acknowledges a coverage notice without claiming a contractual confirmation", async () => {
    list.mockResolvedValue(view({
      decision_scope: "PER_FINDING_TRUST_DECISION", final_approval: "NONE",
      findings: [finding(0, { alert_id: "coverage-alert", risk: {
        title: "Cobertura pendiente", description: "Páginas no examinadas: 40.",
        finding_type: "COBERTURA", coverage_notice: { status: "NOT_EXAMINED" },
      } })],
    }));
    reviewAlert.mockResolvedValue({});
    renderPanel();
    const notice = await screen.findByTestId("coverage-review-notice");
    expect(notice).toHaveTextContent("Páginas no examinadas: 40");
    expect(screen.queryByRole("button", { name: /Confirmar hallazgo/i })).toBeNull();
    await userEvent.click(within(notice).getByRole("button", { name: "Reconocer cobertura pendiente" }));
    await waitFor(() => expect(reviewAlert).toHaveBeenCalledWith("coverage-alert", { decision: "approve", comment: "" }));
    expect(record).not.toHaveBeenCalled();
    expect(await screen.findByText("Aviso reconocido; cobertura sigue pendiente.")).toBeInTheDocument();
  });

  it("hides empty impact and action placeholders while preserving clause and literal quote", async () => {
    const original = finding(0);
    list.mockResolvedValue(view({ findings: [{ ...original, risk: {
      ...original.risk, clause_ref: "Clause 8", source_quote: "8.1 Contractor shall comply.",
      consequences: "Not assessed", financial_impact: "Not quantified",
      schedule_impact: " ", suggested_action: "No specific mitigation",
    } }] }));
    renderPanel();
    await screen.findByTestId("finding-0");
    expect(screen.getByText("Clause 8", { exact: false })).toBeInTheDocument();
    expect(screen.getByTestId("finding-quote-0")).toHaveTextContent("8.1 Contractor shall comply.");
    expect(screen.queryByText(/Consecuencias \(estimación de IA\)/i)).toBeNull();
    expect(screen.queryByText(/Impacto financiero \(estimación de IA\)/i)).toBeNull();
    expect(screen.queryByText(/Impacto en plazo \(estimación de IA\)/i)).toBeNull();
    expect(screen.queryByText(/Acción sugerida/i)).toBeNull();
    expect(screen.getByRole("button", { name: /Confirmar hallazgo/i })).toBeDisabled();
  });

  it("provides unique accessible names and keyboard decisions for multiple findings", async () => {
    renderPanel();
    await screen.findByTestId("finding-0");

    for (const [ordinal, title] of [[0, "Risk 0"], [1, "Risk 1"]] as const) {
      const context = `Hallazgo ${ordinal + 1}: ${title}`;
      expect(screen.getByRole("button", { name: `Confirmar hallazgo — ${context}` })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: `Descartar — ${context}` })).toBeEnabled();
      expect(screen.getByRole("button", { name: `Pedir información — ${context}` })).toBeEnabled();
      expect(screen.getByRole("button", { name: `Corregir — ${context}` })).toBeEnabled();
      expect(screen.getByRole("checkbox", {
        name: `Cita de origen comparada — ${context}`,
      })).toBeInTheDocument();
    }

    const rejectFirst = screen.getByRole("button", {
      name: "Descartar — Hallazgo 1: Risk 0",
    });
    const quoteCompared = screen.getByRole("checkbox", {
      name: "Cita de origen comparada — Hallazgo 1: Risk 0",
    });
    quoteCompared.focus();
    await userEvent.tab();
    expect(rejectFirst).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    expect(screen.getByTestId("finding-reason-0")).toBeInTheDocument();
    expect(screen.getByRole("button", {
      name: "Registrar decisión — Hallazgo 1: Risk 0",
    })).toBeDisabled();
    expect(screen.queryByTestId("finding-reason-1")).not.toBeInTheDocument();
    expect(record).not.toHaveBeenCalled();
  });

  it("blocks final approval until every risk is individually confirmed and reports readiness", async () => {
    const onReady = vi.fn();
    const confirmed = { action: "CONFIRMED", reason: null, proposed_text: null };
    list.mockResolvedValue(view({ findings: [finding(0, { current: confirmed }), finding(1)] }));
    renderPanel(onReady);
    expect(await screen.findByTestId(`review-findings-progress-${ROW}`)).toHaveTextContent("1/2");
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(false));
    expect(screen.getByTestId(`review-findings-progress-${ROW}`)).toHaveTextContent(/Aprobación final bloqueada/i);
  });

  it("does not silently hide the findings when their API request fails", async () => {
    list.mockRejectedValue(new Error("Not found"));
    renderPanel(vi.fn());
    expect(await screen.findByTestId(`review-findings-error-${ROW}`)).toHaveTextContent(/no se pueden cargar los hallazgos de esta revisión/i);
    expect(screen.getByRole("button", { name: /reintentar la carga de hallazgos/i })).toBeInTheDocument();
  });

  it("reports readiness only for an entirely confirmed candidate", async () => {
    const onReady = vi.fn();
    const confirmed = { action: "CONFIRMED", reason: null, proposed_text: null };
    list.mockResolvedValue(view({ findings: [finding(0, { current: confirmed }), finding(1, { current: confirmed })] }));
    renderPanel(onReady);
    await screen.findByTestId("finding-0");
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(true));
  });

  it("S5-02: a reader without REVIEW_FINDING sees the findings but cannot record decisions, and is told why", async () => {
    list.mockResolvedValue(
      view({ capabilities: { mode: "enforce", read_review: true, review_finding: false, approve_candidate: false } }),
    );
    renderPanel();
    expect(await screen.findByTestId(`review-findings-readonly-${ROW}`)).toBeInTheDocument();
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-action-1-DISMISSED")).toBeDisabled();
  });

  it("S5-02: a findings read without capabilities hides nothing (it is only a hint; the server decides)", async () => {
    list.mockResolvedValue(view({ capabilities: null }));
    renderPanel();
    await screen.findByTestId("finding-0");
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    await acknowledgeQuote();
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeEnabled();
    expect(screen.queryByTestId(`review-findings-readonly-${ROW}`)).toBeNull();
  });

  it("lists the findings and says every decision is provisional and separate from the final approval", async () => {
    renderPanel();
    expect(await screen.findByTestId(`review-findings-${ROW}`)).toHaveTextContent("2 hallazgos en este análisis");
    expect(screen.getByTestId(`review-findings-scope-${ROW}`)).toHaveTextContent(/aprobación del análisis es una acción independiente/i);
    expect(screen.getByTestId("finding-0")).toHaveTextContent("Risk 0");
    expect(screen.getByTestId("finding-current-1")).toHaveTextContent("Sin decisión");
  });

  describe("B1 selective run (PER_FINDING_TRUST_DECISION)", () => {
    const selectiveView = (over: object = {}) =>
      view({ decision_scope: "PER_FINDING_TRUST_DECISION", final_approval: "PER_FINDING", ...over });

    it("reports the scope, drops the final-approval wording and never offers a derived version", async () => {
      const onScope = vi.fn();
      list.mockResolvedValue(selectiveView({
        findings: [finding(0, { current: { action: "DISMISSED", reason: "no procede" } }), finding(1)],
      }));
      renderPanel(undefined, onScope);
      const panel = await screen.findByTestId(`review-findings-${ROW}`);
      expect(onScope).toHaveBeenLastCalledWith(true);
      expect(screen.getByTestId(`review-findings-scope-${ROW}`)).toHaveTextContent(/No se aprueba el contrato desde esta pantalla/i);
      expect(panel).not.toHaveTextContent(/Aprobación final bloqueada/i);
      expect(screen.queryByTestId(`derive-panel-${ROW}`)).toBeNull();
      // The second figure counts findings already CONFIRMED with a verified source, and says so.
      const progress = screen.getByTestId(`review-findings-progress-${ROW}`);
      expect(progress).toHaveTextContent(/de 2 hallazgos confirmados con cita verificada\./);
      expect(progress).not.toHaveTextContent(/permite confirmar|según el sistema/i);
    });

    it("decides through POST /alerts/{alert_id}/review (the only B1 path), offers no correction and needs a reason for No procede", async () => {
      reviewAlert.mockResolvedValue({});
      list.mockResolvedValue(selectiveView({
        findings: [finding(0, { alert_id: "alert-uuid-0", finding_hash: "hash-0" })],
      }));
      renderPanel();
      await screen.findByTestId(`review-findings-${ROW}`);
      expect(screen.queryByTestId("finding-action-0-CORRECTION_PROPOSED")).toBeNull();
      await userEvent.click(screen.getByTestId("finding-action-0-DISMISSED"));
      const submit = screen.getByRole("button", { name: /^Registrar decisión/ });
      expect(submit).toBeDisabled();
      await userEvent.type(screen.getByTestId("finding-reason-0"), "El tope está en el anexo 3");
      await userEvent.click(submit);
      await waitFor(() => expect(reviewAlert).toHaveBeenCalledWith("alert-uuid-0", {
        decision: "reject", comment: "El tope está en el anexo 3",
      }));
      expect(record).not.toHaveBeenCalled();
    });

    it("a finding without alert_id is never decided by position or title", async () => {
      list.mockResolvedValue(selectiveView({ findings: [finding(0)] }));
      renderPanel();
      await screen.findByTestId(`review-findings-${ROW}`);
      await userEvent.click(screen.getByTestId("finding-action-0-DISMISSED"));
      await userEvent.type(screen.getByTestId("finding-reason-0"), "motivo");
      await userEvent.click(screen.getByRole("button", { name: /^Registrar decisión/ }));
      await waitFor(() => expect(screen.getByTestId(`review-findings-${ROW}`)).toBeInTheDocument());
      expect(reviewAlert).not.toHaveBeenCalled();
      expect(record).not.toHaveBeenCalled();
    });

    it("a legacy run reports false and keeps the derived-version panel for a dismissal", async () => {
      const onScope = vi.fn();
      list.mockResolvedValue(view({ findings: [finding(0, { current: { action: "DISMISSED", reason: "no procede" } })] }));
      renderPanel(undefined, onScope);
      await screen.findByTestId(`review-findings-${ROW}`);
      expect(onScope).toHaveBeenLastCalledWith(false);
      expect(screen.getByTestId(`derive-panel-${ROW}`)).toBeInTheDocument();
    });
  });

  describe("contract traceability (clause reference and quoted text, apart from the generated description)", () => {
    const QUOTE = "The Contractor shall achieve the structural milestone within 120 days of commencement.";
    const traced = (risk: object) => view({ findings: [finding(0, { risk: { title: "Milestone", description: "A generated summary.", category: "SCHEDULE", ...risk } })] });

    it("shows the clause reference and the verified quote, each apart from the AI-generated description", async () => {
      list.mockResolvedValue(traced({ clause_ref: "3.2", source_quote: QUOTE, source_quote_status: "VERIFIED" }));
      renderPanel();
      await screen.findByTestId("finding-0");
      expect(screen.getByTestId("finding-clause-0")).toHaveTextContent("Referencia contractual: 3.2");
      expect(screen.getByTestId("finding-quote-0")).toHaveTextContent(QUOTE);
      expect(screen.getByTestId("finding-description-0")).toHaveTextContent("Análisis (generado por IA): A generated summary.");
      expect(screen.getByTestId("finding-description-0")).not.toHaveTextContent(QUOTE);
      expect(screen.getByTestId("finding-trace-0")).toHaveTextContent(/Cita encontrada en el texto · página por confirmar/i);
      expect(screen.queryByTestId("finding-quote-missing-0")).toBeNull();
    });

    it("B12 keeps the English EPC penalty citation literal beside Spanish review text", async () => {
      const [, quote] = epcEnglish.clauses[7];
      list.mockResolvedValue(view({ findings: [finding(0, { risk: {
        title: "Penalización por retraso", description: "Penalización diaria con un tope acumulado.",
        category: "LEGAL", clause_ref: "8", source_quote: quote, source_quote_status: "VERIFIED",
      } })] }));
      renderPanel();
      await screen.findByTestId("finding-0");
      expect(screen.getByTestId("finding-clause-0")).toHaveTextContent("Referencia contractual: 8");
      expect(screen.getByTestId("finding-quote-0").textContent).toContain(quote);
      expect(screen.getByTestId("finding-description-0")).toHaveTextContent("Análisis (generado por IA): Penalización diaria con un tope acumulado.");
      expect(screen.getByTestId("finding-description-0")).not.toHaveTextContent(quote);
    });

    it("never shows text as a quotation unless the server verified it: a withheld quote says so", async () => {
      list.mockResolvedValue(
        traced({ clause_ref: "3.1", source_quote: "Sneaked in by a client bug", source_quote_status: "NOT_FOUND_IN_DOCUMENT" }),
      );
      renderPanel();
      await screen.findByTestId("finding-0");
      expect(screen.queryByTestId("finding-quote-0")).toBeNull();
      expect(screen.getByTestId("finding-evidence-badge-0")).toHaveTextContent("Cita no localizada");
      expect(screen.getByTestId("finding-trace-0")).not.toHaveTextContent("Sneaked in by a client bug");
    });

    it("a quote without a VERIFIED status is not shown either, and a missing clause reference is stated, not invented", async () => {
      list.mockResolvedValue(traced({ source_quote: QUOTE }));
      renderPanel();
      await screen.findByTestId("finding-0");
      expect(screen.queryByTestId("finding-quote-0")).toBeNull();
      expect(screen.getByTestId("finding-evidence-badge-0")).toHaveTextContent("Cita no localizada");
      expect(screen.getByTestId("finding-clause-0")).toHaveTextContent("No indicada");
    });

    it("GPT-6: the legacy pdf_quote_status and an unaccredited page never become a PDF claim", async () => {
      list.mockResolvedValue(traced({
        source_quote: QUOTE, source_quote_status: "VERIFIED",
        pdf_quote_status: "PDF_EXACT_UNIQUE", page_number: 8,
      }));
      renderPanel();
      const badge = await screen.findByTestId("finding-evidence-badge-0");
      expect(badge.textContent).toBe("Cita encontrada en el texto · página por confirmar");
    });

    it("GPT-6: PAGE_LOCATED with original PDF UNVERIFIED (#1339) is a suggested page only", async () => {
      list.mockResolvedValue(traced({
        source_quote: QUOTE, source_quote_status: "VERIFIED",
        original_pdf_quote_status: "UNVERIFIED", page_verification_status: "PAGE_LOCATED", page_number: 8,
      }));
      renderPanel();
      const badge = await screen.findByTestId("finding-evidence-badge-0");
      expect(badge.textContent).toBe("Cita encontrada en el texto · pág. 8 por confirmar");
    });

    it("GPT-6: only original_pdf_quote_status VERIFIED with PAGE_LOCATED claims the PDF", async () => {
      list.mockResolvedValue(traced({
        source_quote: QUOTE, source_quote_status: "VERIFIED",
        original_pdf_quote_status: "VERIFIED", page_verification_status: "PAGE_LOCATED", page_number: 8,
      }));
      renderPanel();
      const badge = await screen.findByTestId("finding-evidence-badge-0");
      expect(badge.textContent).toBe("Cita verificada en el PDF · pág. 8");
    });
  });

  describe("derived candidate Vn+1 after a DISMISSED / CORRECTION_PROPOSED decision", () => {
    const decision = (action: string) => ({
      event_id: "e", ledger_revision: 3, action, reason: "no verified quote", proposed_text: null,
      reviewer_id: "u", recorded_at: null,
    });
    const dismissed = () =>
      view({
        ledger_revision: 3,
        findings: [
          finding(0, { current: decision("CONFIRMED") }),
          finding(1, { current: decision("DISMISSED") }),
        ],
      });

    it("offers nothing while no finding is dismissed or corrected", async () => {
      list.mockResolvedValue(view({ findings: [finding(0, { current: decision("CONFIRMED") })] }));
      renderPanel();
      await screen.findByTestId("finding-0");
      expect(screen.queryByTestId(`derive-start-${ROW}`)).toBeNull();
    });

    it("is hidden from a reader without REVIEW_FINDING", async () => {
      list.mockResolvedValue({
        ...dismissed(),
        capabilities: { mode: "enforce", read_review: true, review_finding: false, approve_candidate: false },
      });
      renderPanel();
      await screen.findByTestId("finding-0");
      expect(screen.queryByTestId(`derive-start-${ROW}`)).toBeNull();
    });

    it("asks for explicit confirmation, then sends the SERVER's candidate hash and ledger head and shows Vn+1 as PROPOSED", async () => {
      list.mockResolvedValue(dismissed());
      derive.mockResolvedValue({
        review_row_id: ROW, source_artifact_id: "123e4567-e89b-42d3-a456-426614174001", source_artifact_version: 2, source_artifact_hash: "a".repeat(64),
        derived_artifact_id: "123e4567-e89b-42d3-a456-426614174003", derived_artifact_version: 3, derived_artifact_hash: "b".repeat(64),
        reconciliation_digest: "d", source_ledger_revision: 3, retained: 1, excluded: 1, corrected: 0, replayed: false,
        event_id: "ev", scoring_state: "PENDING_REEVALUATION", derived_state: "PROPOSED",
      });
      renderPanel();
      await userEvent.click(await screen.findByTestId(`derive-start-${ROW}`));
      expect(derive).not.toHaveBeenCalled();
      await userEvent.click(screen.getByTestId(`derive-confirm-${ROW}`));
      await waitFor(() => expect(derive).toHaveBeenCalledTimes(1));
      expect(derive).toHaveBeenCalledWith(ROW, { source_artifact_hash: "a".repeat(64), expected_ledger_revision: 3 });
      expect(await screen.findByTestId(`derived-result-${ROW}`)).toHaveTextContent("versión 3 (pendiente de revisión)");
      expect(screen.getByTestId(`derived-counts-${ROW}`)).toHaveTextContent("Conservados 1, excluidos 1, corregidos 0");
      expect(screen.getByTestId(`derived-result-${ROW}`)).toHaveTextContent(/no se ha aprobado ni dado por fiable nada/i);
    });

    it("fails closed and shows the server's own reason when it refuses the derivation", async () => {
      list.mockResolvedValue(dismissed());
      derive.mockRejectedValue(
        new AxiosError("Conflict", "ERR_BAD_REQUEST", undefined, undefined, {
          status: 409,
          data: { detail: { code: "undecided_findings", message: "Two findings still have no decision.", blockers: [] } },
        } as never),
      );
      renderPanel();
      await userEvent.click(await screen.findByTestId(`derive-start-${ROW}`));
      await userEvent.click(screen.getByTestId(`derive-confirm-${ROW}`));
      expect(await screen.findByTestId(`derive-refused-${ROW}`)).toHaveTextContent(/Two findings still have no decision\. No se ha creado nada/);
      expect(screen.queryByTestId(`derived-result-${ROW}`)).toBeNull();
    });
  });

  it("confirms a finding with the server's own pins and no actor field", async () => {
    renderPanel();
    await acknowledgeQuote();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    const [rowId, body] = record.mock.calls[0];
    expect(rowId).toBe(ROW);
    expect(body).toMatchObject({
      artifact_id: "123e4567-e89b-42d3-a456-426614174001",
      artifact_version: 2,
      artifact_hash: "a".repeat(64),
      document_revision_id: "123e4567-e89b-42d3-a456-426614174002",
      generation: 3,
      fencing_token: 10,
      ordinal: 0,
      action: "CONFIRMED",
      expected_ledger_revision: 0,
      reason: null,
      proposed_text: null,
    });
    expect(body.idempotency_key.length).toBeGreaterThanOrEqual(8);
    expect(Object.keys(body)).not.toContain("reviewer_id");
    expect(Object.keys(body)).not.toContain("tenant_id");
  });

  it("replays an uncertain CONFIRMED with the same idempotency key and exact original CAS pins", async () => {
    // Simulate a response lost AFTER the server may have committed: the GET then
    // returns a newer ledger head. Repeating the POST must still replay the original.
    list.mockResolvedValueOnce(view()).mockResolvedValue(view({ ledger_revision: 3 }));
    record.mockRejectedValueOnce(new Error("Response lost after server commit"));
    renderPanel();

    await acknowledgeQuote();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    const first = record.mock.calls[0][1];
    expect(await screen.findByTestId(`review-findings-refused-${ROW}`)).toBeInTheDocument();
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(1));

    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(2));
    const retried = record.mock.calls[1][1];
    expect(retried).toEqual(first);
    expect(retried.expected_ledger_revision).toBe(0);
    expect(retried.idempotency_key).toBe(first.idempotency_key);
  });

  it("starts a new CONFIRMED request only after an explicit stale-ledger 409 and refreshed server view", async () => {
    const stale = new AxiosError("Conflict", "ERR_BAD_REQUEST", undefined, undefined, {
      status: 409, data: { detail: { code: "stale_ledger_revision" } },
    } as never);
    list.mockResolvedValueOnce(view()).mockResolvedValue(view({ ledger_revision: 3 }));
    record.mockRejectedValueOnce(stale);
    renderPanel();

    await acknowledgeQuote();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    const first = record.mock.calls[0][1];
    expect(await screen.findByTestId(`review-findings-refused-${ROW}`)).toHaveTextContent(/Mientras tanto se registró otra decisión/);
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(1));

    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(2));
    expect(record.mock.calls[1][1].idempotency_key).not.toBe(first.idempotency_key);
    expect(record.mock.calls[1][1].expected_ledger_revision).toBe(3);
  });

  it("replays an uncertain DISMISSED with original body after ledger refresh", async () => {
    list.mockResolvedValueOnce(view()).mockResolvedValue(view({ ledger_revision: 3 }));
    record.mockRejectedValueOnce(new Error("Response lost after server commit"));
    renderPanel();
    await userEvent.click(await screen.findByTestId("finding-action-0-DISMISSED"));
    await userEvent.type(screen.getByTestId("finding-reason-0"), "No verified obligation");
    await userEvent.click(screen.getByTestId("finding-submit-0"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    const first = record.mock.calls[0][1];
    expect(await screen.findByTestId(`review-findings-refused-${ROW}`)).toBeInTheDocument();
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(1));
    await userEvent.click(screen.getByTestId("finding-submit-0"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(2));
    expect(record.mock.calls[1][1]).toEqual(first);
    expect(record.mock.calls[1][1].expected_ledger_revision).toBe(0);
  });

  it("re-bases a DISMISSED decision with a new key after definite stale-ledger 409", async () => {
    list.mockResolvedValueOnce(view()).mockResolvedValue(view({ ledger_revision: 4 }));
    record.mockRejectedValueOnce(new AxiosError("Conflict", "ERR_BAD_REQUEST", undefined, undefined, {
      status: 409, data: { detail: { code: "stale_ledger_revision" } },
    } as never));
    renderPanel();
    await userEvent.click(await screen.findByTestId("finding-action-0-DISMISSED"));
    await userEvent.type(screen.getByTestId("finding-reason-0"), "Document superseded");
    await userEvent.click(screen.getByTestId("finding-submit-0"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    const old = record.mock.calls[0][1];
    expect(await screen.findByTestId(`review-findings-refused-${ROW}`)).toHaveTextContent(/Mientras tanto se registró otra decisión/);
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(1));
    await userEvent.click(screen.getByTestId("finding-submit-0"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(2));
    const rebased = record.mock.calls[1][1];
    expect(rebased.idempotency_key).not.toBe(old.idempotency_key);
    expect(rebased.expected_ledger_revision).toBe(4);
  });

  it("never replays a CONFIRMED request into a different reviewRowId on the same artifact", async () => {
    list.mockImplementation((rowId: string) => Promise.resolve(view({ review_row_id: rowId })));
    record.mockRejectedValueOnce(new Error("Lost response"));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = (rowId: string) => (
      <QueryClientProvider client={client}>
        <ReviewFindingsPanel reviewRowId={rowId} />
      </QueryClientProvider>
    );
    const rendered = render(ui(ROW));
    await acknowledgeQuote();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    const first = record.mock.calls[0][1];
    expect(await screen.findByTestId(`review-findings-refused-${ROW}`)).toBeInTheDocument();
    rendered.rerender(ui("row-2"));
    await waitFor(() => expect(list).toHaveBeenCalledWith("row-2", expect.anything()));
    await acknowledgeQuote();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(2));
    expect(record.mock.calls[1][0]).toBe("row-2");
    expect(record.mock.calls[1][1].idempotency_key).not.toBe(first.idempotency_key);
  });

  it("will not submit a dismissal or a correction without the reason (and text) the API requires", async () => {
    renderPanel();
    await userEvent.click(await screen.findByTestId("finding-action-1-DISMISSED"));
    const submit = screen.getByTestId("finding-submit-1");
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByTestId("finding-reason-1"), "waived by the owner");
    expect(submit).toBeEnabled();
    await userEvent.click(submit);
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    expect(record.mock.calls[0][1]).toMatchObject({ ordinal: 1, action: "DISMISSED", reason: "waived by the owner", proposed_text: null });

    await userEvent.click(screen.getByTestId("finding-action-0-CORRECTION_PROPOSED"));
    await userEvent.type(screen.getByTestId("finding-reason-0"), "wrong date");
    expect(screen.getByTestId("finding-submit-0")).toBeDisabled();
    await userEvent.type(screen.getByTestId("finding-text-0"), "Penalty applies after 30/09/2027");
    expect(screen.getByTestId("finding-submit-0")).toBeEnabled();
  });

  it("shows the recorded decision as provisional, with its reason and how many decisions exist", async () => {
    list.mockResolvedValue(
      view({
        ledger_revision: 2,
        findings: [
          finding(0, {
            current: { event_id: "e2", ledger_revision: 2, action: "DISMISSED", reason: "not applicable", reviewer_id: "u" },
            history: [
              { event_id: "e1", ledger_revision: 1, action: "NEEDS_INFO", reason: "ask legal", reviewer_id: "u" },
              { event_id: "e2", ledger_revision: 2, action: "DISMISSED", reason: "not applicable", reviewer_id: "u" },
            ],
          }),
        ],
      }),
    );
    renderPanel();
    expect(await screen.findByTestId("finding-current-0")).toHaveTextContent("Descartado");
    expect(screen.getByTestId("finding-0")).toHaveTextContent("Motivo: not applicable");
    expect(screen.getByTestId("finding-0")).toHaveTextContent("2 decisiones registradas; prevalece la última.");
  });

  it("fails closed when a background findings read errors despite stale cached empty results", async () => {
    const onReady = vi.fn();
    list.mockResolvedValueOnce(view({ findings: [] })).mockRejectedValueOnce(new Error("Network outage"));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ReviewFindingsPanel reviewRowId={ROW} onReadinessChange={onReady} />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(false));
    await client.invalidateQueries({ queryKey: reviewFindingsKey(auth.orgId, auth.userId, ROW) });
    expect(await screen.findByTestId(`review-findings-error-${ROW}`)).toBeInTheDocument();
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(false));
  });

  it("A30a: after a server-accepted confirmation shows a visible success notice and a decided state", async () => {
    const confirmed = { event_id: "e1", ledger_revision: 1, action: "CONFIRMED", reason: null, reviewer_id: "u" };
    list
      .mockResolvedValueOnce(view())
      .mockResolvedValue(view({ ledger_revision: 1, findings: [finding(0, { current: confirmed, history: [confirmed] }), finding(1)] }));
    renderPanel();
    await acknowledgeQuote();
    expect(screen.queryByTestId("finding-recorded-0")).not.toBeInTheDocument();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    const notice = await screen.findByTestId("finding-recorded-0");
    expect(notice).toHaveAttribute("role", "status");
    expect(notice).toHaveTextContent("Hallazgo confirmado ✓");
    await waitFor(() => expect(screen.getByTestId("finding-current-0")).toHaveTextContent("Hallazgo confirmado"));
    expect(screen.getByTestId("finding-recorded-0")).toHaveTextContent("Hallazgo confirmado ✓");
    // Decided: a second confirmation needs a fresh, deliberate source comparison.
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-source-reviewed-0")).not.toBeChecked();
    expect(record).toHaveBeenCalledTimes(1);
    // Only the decided finding carries the notice.
    expect(screen.queryByTestId("finding-recorded-1")).not.toBeInTheDocument();
  });

  it("A30a: never shows the success notice for a refused confirmation", async () => {
    record.mockRejectedValue(new AxiosError("conflict", "409", undefined, undefined, {
      status: 409, data: { detail: { code: "stale_ledger_revision" } },
    } as never));
    renderPanel();
    await acknowledgeQuote();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    expect(await screen.findByTestId(`review-findings-refused-${ROW}`)).toBeInTheDocument();
    expect(screen.queryByTestId("finding-recorded-0")).not.toBeInTheDocument();
    expect(screen.getByTestId("finding-current-0")).toHaveTextContent("Sin decisión");
  });

  it("A30a: hides the notice if the refreshed server state contradicts it", async () => {
    const other = { event_id: "e9", ledger_revision: 1, action: "NEEDS_INFO", reason: "x", reviewer_id: "u2" };
    list
      .mockResolvedValueOnce(view())
      .mockResolvedValue(view({ ledger_revision: 1, findings: [finding(0, { current: other, history: [other] }), finding(1)] }));
    renderPanel();
    await acknowledgeQuote();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(screen.getByTestId("finding-current-0")).toHaveTextContent("Información solicitada"));
    expect(screen.queryByTestId("finding-recorded-0")).not.toBeInTheDocument();
  });

  it("says plainly what a refusal means and refreshes instead of guessing", async () => {
    const refusal = new AxiosError("conflict", "409", undefined, undefined, {
      status: 409,
      data: { detail: { code: "stale_ledger_revision" } },
    } as never);
    record.mockRejectedValue(refusal);
    renderPanel();
    await acknowledgeQuote();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    expect(await screen.findByTestId(`review-findings-refused-${ROW}`)).toHaveTextContent(/Mientras tanto se registró otra decisión/);
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(1));
  });

  it("shows a blocking error and retry when the individual findings API returns 404", async () => {
    list.mockRejectedValue(new AxiosError("nf", "404", undefined, undefined, { status: 404, data: {} } as never));
    renderPanel();
    const error = await screen.findByTestId(`review-findings-error-${ROW}`);
    expect(error).toHaveTextContent(/no se pueden cargar los hallazgos/i);
    expect(error).toHaveTextContent(/aprobación final no está disponible/i);
    expect(screen.getByRole("button", { name: /reintentar la carga de hallazgos/i })).toBeInTheDocument();
  });

  it("blocks final approval for an empty findings list without verified analysis coverage", async () => {
    const onReady = vi.fn();
    list.mockResolvedValue(view({ findings: [] }));
    renderPanel(onReady);
    expect(await screen.findByTestId(`review-findings-empty-${ROW}`)).toHaveTextContent(/No hay hallazgos individuales/i);
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(false));
    expect(screen.getByTestId(`review-findings-progress-${ROW}`)).toHaveTextContent(/Aprobación final bloqueada/i);
  });

  it("S5 runner race: a card mounted before the candidate was replaced first paints the CACHED empty read, then the fresh findings", async () => {
    // Hypothesis of run 41404854469: the review was painted while its candidate listed no findings (read cached), the
    // controlled candidate was seeded afterwards, and the panel is mounted again with the stale read still cached.
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(reviewFindingsKey(auth.orgId, auth.userId, ROW), view({ findings: [] }));
    let fresh: (value: unknown) => void = () => undefined;
    list.mockImplementation(() => new Promise((resolve) => { fresh = resolve; }));
    render(
      <QueryClientProvider client={client}>
        <ReviewFindingsPanel reviewRowId={ROW} />
      </QueryClientProvider>,
    );
    // First paint: the panel is already visible (not loading) and shows ZERO findings -- the state a runner must not trust.
    expect(await screen.findByTestId(`review-findings-empty-${ROW}`)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Hallazgos de este análisis" })).toBeInTheDocument();
    expect(screen.queryAllByTestId(/^finding-\d+$/)).toHaveLength(0);
    // The fresh read (five findings) arrives while the panel is on screen and replaces it.
    fresh(view({ findings: [finding(0), finding(1), finding(2), finding(3), finding(4)] }));
    await waitFor(() => expect(screen.getAllByTestId(/^finding-\d+$/)).toHaveLength(5));
    expect(screen.queryByTestId(`review-findings-empty-${ROW}`)).toBeNull();
  });
});


describe("HITL-UX-01 concise, source-bounded risk review", () => {
  it("shows a short executive view and keeps the full AI analysis and literal evidence behind a disclosure", async () => {
    const full = "The contract exposes the client to additional costs through a fixed retention and an undefined certificate issuance date. ".repeat(7);
    list.mockResolvedValue(view({ findings: [finding(0, {
      risk: {
        title: "Retention release without deadline",
        category: "BUDGET",
        severity: "HIGH",
        description: full,
        mitigation_suggestion: "Negotiate a release deadline and a partial release milestone.",
        consequences: "Retention may stay outstanding until the certificate is issued.",
        financial_impact: "Working capital exposure; amount not quantified.",
        source_locator: "Section 2.3",
        clause_ref: "2.3",
        source_quote: "A retention of 5% shall be withheld from each payment.",
        source_quote_status: "VERIFIED",
      },
    })] }));
    renderPanel();
    const executive = await screen.findByTestId("finding-brief-0");
    expect(executive.textContent?.length).toBeLessThan(220);
    expect(screen.getByTestId("finding-action-summary-0")).toHaveTextContent("Negotiate a release deadline");
    expect(screen.getByTestId("finding-consequences-0")).toHaveTextContent("Retention may stay outstanding");
    expect(screen.getByTestId("finding-impact-0")).toHaveTextContent("amount not quantified");
    expect(screen.getByTestId("finding-original-location-0")).toHaveTextContent("Cita encontrada en el texto · Section 2.3 · página por confirmar");
    expect(screen.getByTestId("finding-evidence-0")).not.toHaveAttribute("open");
    await userEvent.click(screen.getByText("Ver cita y explicación de la IA"));
    expect(screen.getByTestId("finding-evidence-0")).toHaveAttribute("open");
    expect(screen.getByTestId("finding-description-0")).toHaveTextContent(full.trim());
    expect(screen.getByTestId("finding-quote-0")).toHaveTextContent("A retention of 5%");
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-interpretation-warning")).toHaveTextContent("La IA puede equivocarse: compara su interpretación con la cita antes de decidir.");
    await userEvent.click(screen.getByTestId("finding-source-reviewed-0"));
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeEnabled();
  });

  it("§5.2: demands deliberate source comparison before a provisional confirmation of contradictory AI prose", async () => {
    list.mockResolvedValue(view({ findings: [finding(0, {
      risk: {
        title: "Defect rectification",
        category: "QUALITY", severity: "HIGH", clause_ref: "5.2",
        description: "There is no agreed timeframe for the Contractor to rectify defects.",
        source_quote: "Defective work identified during inspection shall be rectified at the Contractor's cost within fourteen (14) days of written notice.",
        source_quote_status: "VERIFIED",
      },
    })] }));
    renderPanel();
    await screen.findByTestId("finding-0");
    expect(screen.getByTestId("finding-quote-0")).toHaveTextContent("within fourteen (14) days");
    expect(screen.getByTestId("finding-brief-0")).toHaveTextContent("no agreed timeframe");
    expect(screen.getByTestId("finding-interpretation-warning")).toHaveTextContent("La IA puede equivocarse: compara su interpretación con la cita antes de decidir.");
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-action-0-CORRECTION_PROPOSED")).toBeEnabled();
    expect(record).not.toHaveBeenCalled();
    await userEvent.click(screen.getByTestId("finding-source-reviewed-0"));
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeEnabled();
    expect(record).not.toHaveBeenCalled();
  });

  it("does not invent a contradiction from linguistic keywords: manual comparison is required, not a legal verdict", async () => {
    list.mockResolvedValue(view({ findings: [finding(0, {
      risk: { title: "Timely cure", description: "The Contractor has a defined cure period.",
        source_quote: "Defects must be rectified within fourteen (14) days of written notice.",
        source_quote_status: "VERIFIED" },
    })] }));
    renderPanel();
    await screen.findByTestId("finding-0");
    expect(screen.queryByTestId("finding-source-conflict-0")).toBeNull();
    expect(screen.getByTestId("finding-interpretation-warning")).toHaveTextContent("La IA puede equivocarse: compara su interpretación con la cita antes de decidir.");
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    await userEvent.click(screen.getByTestId("finding-source-reviewed-0"));
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeEnabled();
  });

  it("shows both independent business impact axes without inferring missing currency units", async () => {
    list.mockResolvedValue(view({ findings: [finding(0, {
      risk: { title: "Retention and delay", description: "Impacts projected by the model",
        financial_impact: 120000, schedule_impact: "21 days, unverified" },
    })] }));
    renderPanel();
    await screen.findByTestId("finding-0");
    expect(screen.getByTestId("finding-financial-impact-0")).toHaveTextContent("120000 (unidad o moneda no indicada)");
    expect(screen.getByTestId("finding-schedule-impact-0")).toHaveTextContent("21 days, unverified");
    expect(screen.getByTestId("finding-impact-0")).toHaveTextContent(/estimación de IA/i);
  });

  it("does not confuse legacy impact severity with quantified commercial impact", async () => {
    list.mockResolvedValue(view({ findings: [finding(0, {
      risk: { title: "Delay risk", description: "Potential delay", severity: "HIGH", impact: "HIGH" },
    })] }));
    renderPanel();
    await screen.findByTestId("finding-0");
    expect(screen.getByTestId("finding-0")).toHaveTextContent("Alta");
    expect(screen.queryByTestId("finding-impact-0")).not.toBeInTheDocument();
    expect(screen.queryByTestId("finding-consequences-0")).not.toBeInTheDocument();
  });

  it("does not invent a source contradiction when the purported quote is unverified", async () => {
    list.mockResolvedValue(view({ findings: [finding(0, {
      risk: {
        title: "Defect rectification",
        description: "No agreed timeframe is defined.",
        source_quote: "within fourteen (14) days of written notice",
        source_quote_status: "NOT_FOUND_IN_DOCUMENT",
      },
    })] }));
    renderPanel();
    await screen.findByTestId("finding-0");
    expect(screen.queryByTestId("finding-source-conflict-0")).toBeNull();
    expect(screen.queryByTestId("finding-quote-0")).toBeNull();
    expect(screen.getByTestId("finding-evidence-badge-0")).toHaveTextContent("Cita no localizada");
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-action-0-NEEDS_INFO")).toBeEnabled();
    expect(screen.getByTestId("finding-action-0-CORRECTION_PROPOSED")).toBeEnabled();
    expect(record).not.toHaveBeenCalled();
  });
});


/** UX-REG-04 permanent adversarial cases: a checkbox is tied to a complete pinned source, not to a risk digest. */
describe("UX-REG-04 source comparison identity and stale responses", () => {
  const traced = (risk: object = {}) => finding(0, {
    risk: {
      title: "Milestone", description: "Analysis requiring a source comparison", category: "TIME",
      source_quote: "Defects must be corrected within fourteen days.",
      source_quote_status: "VERIFIED", ...risk,
    },
  });
  const candidate = (changes: object = {}) => view({ findings: [traced()], ...changes });
  const key = () => reviewFindingsKey(auth.orgId, auth.userId, ROW);

  function mount() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const panel = () => (
      <QueryClientProvider client={client}>
        <ReviewFindingsPanel reviewRowId={ROW} />
      </QueryClientProvider>
    );
    const rendered = render(panel());
    return { client, rerender: () => rendered.rerender(panel()) };
  }

  async function acknowledge() {
    await screen.findByTestId("finding-source-reviewed-0");
    await userEvent.click(screen.getByTestId("finding-source-reviewed-0"));
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeEnabled();
  }

  beforeEach(() => {
    vi.clearAllMocks();
    auth.orgId = "o";
    auth.userId = "u";
    auth.isLoaded = true;
    list.mockResolvedValue(candidate());
    record.mockResolvedValue({ event_id: "e", ledger_revision: 1, replayed: false });
  });

  it.each([
    ["document revision", { document_revision_id: "123e4567-e89b-42d3-a456-426614174004" }],
    ["generation", { generation: 4 }],
    ["fencing token", { fencing_token: 11 }],
    ["artifact version", { artifact_version: 3 }],
    ["artifact identity", { artifact_id: "123e4567-e89b-42d3-a456-426614174003" }],
    ["artifact digest", { artifact_hash: "b".repeat(64) }],
  ])("requires fresh comparison on %s even with unchanged risk ID and previous digest where applicable", async (_name, change) => {
    list.mockResolvedValueOnce(candidate()).mockResolvedValueOnce(candidate(change));
    const { client } = mount();
    await acknowledge();
    await client.invalidateQueries({ queryKey: key() });
    await waitFor(() => expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled());
    expect(screen.getByTestId("finding-source-reviewed-0")).not.toBeChecked();
    expect(record).not.toHaveBeenCalled();
    await acknowledge();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    expect(record.mock.calls[0][1]).toMatchObject(change);
  });

  it("does not reuse A's acknowledgement after candidate A -> B -> A", async () => {
    list.mockResolvedValueOnce(candidate())
      .mockResolvedValueOnce(candidate({ generation: 4 }))
      .mockResolvedValueOnce(candidate());
    const { client } = mount();
    await acknowledge();
    await client.invalidateQueries({ queryKey: key() });
    await waitFor(() => expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled());
    await client.invalidateQueries({ queryKey: key() });
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-source-reviewed-0")).not.toBeChecked();
  });

  it("disables confirmation during a pending refetch and rejects the old comparison after its response", async () => {
    let respond: ((next: unknown) => void) | undefined;
    list.mockResolvedValueOnce(candidate()).mockImplementationOnce(
      () => new Promise((resolve) => { respond = resolve; }),
    );
    const { client } = mount();
    await acknowledge();
    const refresh = client.invalidateQueries({ queryKey: key() });
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-source-reviewed-0")).toBeDisabled();
    expect(record).not.toHaveBeenCalled();
    respond?.(candidate({ fencing_token: 12 }));
    await refresh;
    await waitFor(() => expect(screen.getByTestId("finding-source-reviewed-0")).not.toBeChecked());
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
  });

  it("clears the comparison on error and requires fresh acknowledgement after retry of the same revision", async () => {
    list.mockResolvedValueOnce(candidate())
      .mockRejectedValueOnce(new Error("source temporarily unavailable"))
      .mockResolvedValueOnce(candidate());
    const { client } = mount();
    await acknowledge();
    await client.invalidateQueries({ queryKey: key() });
    expect(await screen.findByTestId(`review-findings-error-${ROW}`)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /reintentar la carga de hallazgos/i }));
    await screen.findByTestId("finding-source-reviewed-0");
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(record).not.toHaveBeenCalled();
  });

  it.each([
    ["document revision", { document_revision_id: null }],
    ["generation", { generation: undefined }],
    ["fencing token", { fencing_token: null }],
    ["artifact identifier", { artifact_id: "" }],
    ["review id mismatch", { review_row_id: "different-row" }],
  ])("fails closed when %s is unavailable or inconsistent", async (_name, change) => {
    list.mockResolvedValue(candidate(change));
    mount();
    expect(await screen.findByTestId("finding-invalid-source-0")).toHaveTextContent(/no se ha podido comprobar la identidad/i);
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-source-reviewed-0")).toBeDisabled();
    expect(record).not.toHaveBeenCalled();
  });

  it("does not replay an uncertain old CONFIRMED across new generation or fence", async () => {
    const shifted = candidate({ generation: 5, fencing_token: 13 });
    list.mockResolvedValueOnce(candidate()).mockResolvedValue(shifted);
    record.mockRejectedValueOnce(new Error("response lost"));
    const { client } = mount();
    await acknowledge();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    const old = record.mock.calls[0][1];
    await client.invalidateQueries({ queryKey: key() });
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    await acknowledge();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(2));
    const now = record.mock.calls[1][1];
    expect(now).toMatchObject({ generation: 5, fencing_token: 13 });
    expect(now.idempotency_key).not.toBe(old.idempotency_key);
  });

  it("invalidates org and user scope without carrying a previous acknowledgement", async () => {
    const { rerender } = mount();
    await acknowledge();
    auth.orgId = "new-org";
    rerender();
    await waitFor(() => expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled());
    await acknowledge();
    auth.userId = "other-user";
    rerender();
    await waitFor(() => expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled());
    expect(record).not.toHaveBeenCalled();
  });
});


/** CORE #6993556886: terminal readiness is independent of a historical CONFIRMED label.
 * Neither a missing source pin nor unverified text is evidence of a valid final signature.
 * No test mutates persisted decisions: mocked read model remains the authoritative history.
 */
describe("CORE evidence policy — validated confirmation and final readiness", () => {
  const confirmed = { action: "CONFIRMED", reason: null, proposed_text: null, reviewer_id: "reviewer" };
  const previouslyConfirmed = (ordinal: number, overrides: object = {}) =>
    finding(ordinal, { current: confirmed, ...overrides });
  const complete = (overrides: object = {}) =>
    view({ findings: [previouslyConfirmed(0), previouslyConfirmed(1)], ...overrides });

  beforeEach(() => {
    vi.clearAllMocks();
    auth.orgId = "o";
    auth.userId = "u";
    auth.isLoaded = true;
    record.mockResolvedValue({ event_id: "e", ledger_revision: 1, replayed: false });
    list.mockResolvedValue(complete());
  });

  it.each([
    ["document_revision_id null", { document_revision_id: null }],
    ["document_revision_id blank", { document_revision_id: "" }],
    ["generation null", { generation: null }],
    ["generation not numeric", { generation: "3" }],
    ["generation fractional", { generation: 3.5 }],
    ["generation negative", { generation: -1 }],
    ["fencing_token null", { fencing_token: null }],
    ["fencing_token missing", { fencing_token: undefined }],
    ["fencing_token fractional", { fencing_token: 10.5 }],
    ["fencing_token negative", { fencing_token: -1 }],
    ["review_row_id mismatch", { review_row_id: "unrelated-review" }],
    ["artifact_id empty", { artifact_id: "" }],
    ["artifact_version null", { artifact_version: null }],
    ["artifact_version zero", { artifact_version: 0 }],
  ])("keeps every existing CONFIRMED but refuses final readiness with %s", async (_case, badPin) => {
    const onReady = vi.fn();
    list.mockResolvedValue(complete(badPin));
    renderPanel(onReady);
    expect(await screen.findByTestId("finding-0")).toHaveTextContent("Confirmación anterior: evidencia incompleta; aprobación final bloqueada");
    expect(screen.getByTestId("finding-current-1")).toHaveTextContent("Confirmación anterior: evidencia incompleta; aprobación final bloqueada");
    expect(screen.getByTestId(`review-findings-progress-${ROW}`)).toHaveTextContent("2/2");
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(false));
    expect(record).not.toHaveBeenCalled();
  });

  it("distinguishes recorded approvals from presently source-eligible findings when evidence is incomplete", async () => {
    const onReady = vi.fn();
    list.mockResolvedValue(complete({
      findings: [
        previouslyConfirmed(0),
        previouslyConfirmed(1, {
          risk: {
            title: "Risk 1", description: "Unverified historical AI interpretation",
            source_quote_status: "UNVERIFIED", source_quote: "Untrusted text", page_number: 12,
          },
        }),
      ],
    }));
    renderPanel(onReady);
    expect(await screen.findByTestId("finding-current-0")).toHaveTextContent(
      "Hallazgo confirmado",
    );
    expect(screen.getByTestId("finding-current-1")).toHaveTextContent(
      "Confirmación anterior: evidencia incompleta; aprobación final bloqueada",
    );
    const summary = screen.getByTestId(`review-findings-progress-${ROW}`);
    expect(summary).toHaveTextContent("2/2 confirmados");
    expect(summary).toHaveTextContent("1/2 con evidencia válida para confirmar");
    expect(screen.getByTestId("finding-evidence-badge-1")).toHaveTextContent("Cita no localizada");
    expect(screen.getByTestId("finding-action-1-CONFIRMED")).toBeDisabled();
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(false));
    expect(record).not.toHaveBeenCalled();
  });

  it("rejects final readiness if only one of two historical CONFIRMED risks lacks a VERIFIED literal", async () => {
    const onReady = vi.fn();
    list.mockResolvedValue(complete({
      findings: [
        previouslyConfirmed(0),
        previouslyConfirmed(1, {
          risk: { title: "Risk 1", description: "Claim from an unverified source",
            source_quote: "Text that cannot be relied on", source_quote_status: "NOT_FOUND_IN_DOCUMENT" },
        }),
      ],
    }));
    renderPanel(onReady);
    expect(await screen.findByTestId("finding-current-1")).toHaveTextContent("Confirmación anterior: evidencia incompleta; aprobación final bloqueada");
    expect(screen.getByTestId(`review-findings-progress-${ROW}`)).toHaveTextContent("2/2");
    expect(screen.getByTestId("finding-action-1-CONFIRMED")).toBeDisabled();
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(false));
    expect(record).not.toHaveBeenCalled();
  });

  it("allows readiness with nonempty VERIFIED quotations, complete pins and individually CONFIRMED findings", async () => {
    const onReady = vi.fn();
    renderPanel(onReady);
    expect(await screen.findByTestId("finding-current-0")).toHaveTextContent("Hallazgo confirmado");
    expect(screen.getByTestId("finding-quote-1")).toHaveTextContent("Contract clause 1");
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(true));
    expect(record).not.toHaveBeenCalled();
  });

  it.each([
    ["no source status", { source_quote: "An unattributed quotation" }],
    ["explicit unverified", { source_quote_status: "UNVERIFIED", source_quote: "Unverified text" }],
    ["literal not found", { source_quote_status: "NOT_FOUND_IN_DOCUMENT", source_quote: "An invented clause" }],
    ["VERIFIED without actual text", { source_quote_status: "VERIFIED", source_quote: "   " }],
  ])("blocks new CONFIRMED when %s, while leaving NEEDS_INFO and correction available", async (_case, risk) => {
    const onReady = vi.fn();
    const base = { title: "Risk 0", description: "Needs a legal source", category: "TIME" };
    list.mockResolvedValue(view({ findings: [finding(0, { risk: { ...base, ...risk } })] }));
    renderPanel(onReady);
    expect(await screen.findByTestId("finding-0")).toHaveTextContent("Risk 0");
    const confirm = screen.getByTestId("finding-action-0-CONFIRMED");
    expect(confirm).toBeDisabled();
    expect(screen.queryByTestId("finding-source-reviewed-0")).toBeNull();
    expect(screen.getByTestId("finding-evidence-badge-0")).toHaveTextContent("Cita no localizada");
    expect(screen.getByTestId("finding-action-0-NEEDS_INFO")).toBeEnabled();
    expect(screen.getByTestId("finding-action-0-CORRECTION_PROPOSED")).toBeEnabled();
    await userEvent.click(confirm);
    expect(record).not.toHaveBeenCalled();
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(false));
    await userEvent.click(screen.getByTestId("finding-action-0-NEEDS_INFO"));
    await userEvent.type(screen.getByTestId("finding-reason-0"), "Please verify the original contract clause");
    await userEvent.click(screen.getByTestId("finding-submit-0"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    expect(record.mock.calls[0][1]).toMatchObject({ action: "NEEDS_INFO", reason: "Please verify the original contract clause" });
    expect(record.mock.calls[0][1].action).not.toBe("CONFIRMED");
  });

  it("a verified literal alone is insufficient to create CONFIRMED until human comparison is acknowledged", async () => {
    list.mockResolvedValue(view({ findings: [finding(0)] }));
    renderPanel();
    expect(await screen.findByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(record).not.toHaveBeenCalled();
    await acknowledgeQuote();
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeEnabled();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    expect(record.mock.calls[0][1]).toMatchObject({ action: "CONFIRMED" });
  });

  // IDENT-05: nonempty strings can still violate the backend CandidateReviewIdentity contract.
  // Keep the existing ledger decisions visible; only readiness and new confirmation fail closed.
  it.each([
    ["artifact id arbitrary text", { artifact_id: "oops" }],
    ["artifact id malformed 32 hex", { artifact_id: "f".repeat(31) + "z" }],
    ["artifact id malformed UUID groups", { artifact_id: "123e4567-e89b-42d3-a456-42661417400" }],
    ["document revision arbitrary text", { document_revision_id: "not-a-uuid" }],
    ["document revision invalid hex", { document_revision_id: "123e4567-e89b-42d3-a456-42661417400z" }],
    ["document revision malformed group", { document_revision_id: "123e4567-e89b-42d3-a456-42661417400" }],
    ["hash arbitrary text", { artifact_hash: "not-sha256" }],
    ["hash incomplete", { artifact_hash: "a".repeat(63) }],
    ["hash oversized", { artifact_hash: "a".repeat(65) }],
    ["hash nonhex", { artifact_hash: "a".repeat(63) + "g" }],
    ["hash uppercase hex", { artifact_hash: "A".repeat(64) }],
  ])("IDENT-05: %s blocks final readiness without rewriting historical CONFIRMED", async (_label, invalid) => {
    const onReady = vi.fn();
    list.mockResolvedValue(complete(invalid));
    renderPanel(onReady);
    await screen.findByTestId("finding-0");
    expect(screen.getByTestId("finding-current-0")).toHaveTextContent("Confirmación anterior: evidencia incompleta; aprobación final bloqueada");
    expect(screen.getByTestId("finding-current-1")).toHaveTextContent("Confirmación anterior: evidencia incompleta; aprobación final bloqueada");
    expect(screen.getByTestId(`review-findings-progress-${ROW}`)).toHaveTextContent("2/2");
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-action-0-NEEDS_INFO")).toBeEnabled();
    expect(screen.getByTestId("finding-action-0-CORRECTION_PROPOSED")).toBeEnabled();
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(false));
    expect(record).not.toHaveBeenCalled();
  });

  it.each([
    ["artifact id arbitrary text", { artifact_id: "oops" }],
    ["revision arbitrary text", { document_revision_id: "not-a-uuid" }],
    ["hash nonhex", { artifact_hash: "a".repeat(63) + "z" }],
    ["hash incomplete", { artifact_hash: "a".repeat(63) }],
    ["hash uppercase", { artifact_hash: "A".repeat(64) }],
  ])("IDENT-05: %s blocks new CONFIRMED despite VERIFIED quote and available comparison", async (_label, invalid) => {
    list.mockResolvedValue(view({ findings: [finding(0)], ...invalid }));
    renderPanel();
    await screen.findByTestId("finding-0");
    expect(screen.getByTestId("finding-quote-0")).toHaveTextContent("Contract clause 0");
    expect(screen.getByTestId("finding-invalid-source-0")).toHaveTextContent(/no se ha podido comprobar la identidad/i);
    expect(screen.getByTestId("finding-source-reviewed-0")).toBeDisabled();
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-action-0-NEEDS_INFO")).toBeEnabled();
    expect(screen.getByTestId("finding-action-0-CORRECTION_PROPOSED")).toBeEnabled();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    expect(record).not.toHaveBeenCalled();
  });

  it.each([
    ["canonical UUIDs", {
      artifact_id: "123e4567-e89b-42d3-a456-426614174001",
      document_revision_id: "123e4567-e89b-42d3-a456-426614174002",
      artifact_hash: "b".repeat(64),
    }],
    ["uppercase canonical UUIDs", {
      artifact_id: "123E4567-E89B-42D3-A456-426614174001",
      document_revision_id: "123E4567-E89B-42D3-A456-426614174002",
      artifact_hash: "f".repeat(64),
    }],
    ["compact backend UUID representation", {
      artifact_id: "123e4567e89b42d3a456426614174001",
      document_revision_id: "123e4567e89b42d3a456426614174002",
      artifact_hash: "0".repeat(64),
    }],
  ])("IDENT-05 positive: %s permits readiness for already valid decisions", async (_label, good) => {
    const onReady = vi.fn();
    list.mockResolvedValue(complete(good));
    renderPanel(onReady);
    expect(await screen.findByTestId("finding-current-0")).toHaveTextContent("Hallazgo confirmado");
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(true));
    expect(record).not.toHaveBeenCalled();
  });

  it("IDENT-05 positive: a UUID and digest valid against backend still require human comparison for new CONFIRMED", async () => {
    list.mockResolvedValue(view({ findings: [finding(0)] }));
    renderPanel();
    expect(await screen.findByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    await acknowledgeQuote();
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeEnabled();
    await userEvent.click(screen.getByTestId("finding-action-0-CONFIRMED"));
    await waitFor(() => expect(record).toHaveBeenCalledTimes(1));
    expect(record.mock.calls[0][1]).toMatchObject({
      artifact_id: "123e4567-e89b-42d3-a456-426614174001",
      document_revision_id: "123e4567-e89b-42d3-a456-426614174002",
      artifact_hash: "a".repeat(64),
      action: "CONFIRMED",
    });
  });

  it("does not discard a valid historical decision because a different finding needs new evidence", async () => {
    const onReady = vi.fn();
    list.mockResolvedValue(view({
      findings: [previouslyConfirmed(0), finding(1, {
        risk: { title: "Risk 1", description: "No source yet", source_quote_status: "NOT_FOUND_IN_DOCUMENT" },
      })],
    }));
    renderPanel(onReady);
    expect(await screen.findByTestId("finding-current-0")).toHaveTextContent("Hallazgo confirmado");
    expect(screen.getByTestId("finding-current-1")).toHaveTextContent("Sin decisión");
    expect(screen.getByTestId("finding-action-1-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-action-1-NEEDS_INFO")).toBeEnabled();
    expect(screen.getByTestId("finding-action-1-CORRECTION_PROPOSED")).toBeEnabled();
    expect(screen.getByTestId(`review-findings-progress-${ROW}`)).toHaveTextContent("1/2");
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(false));
    expect(record).not.toHaveBeenCalled();
  });
});


describe("JV1-A21 grouped business risk review (synthetic)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    list.mockResolvedValue(view({
      findings: [
        finding(0, { risk: {
          title: "Synthetic schedule exposure", description: "Contractual delay",
          category: "SCHEDULE", severity: "UNASSESSED", source_quote_status: "VERIFIED",
          source_quote: "Synthetic clause on milestone timing.", page_number: 9,
          // A page is shown only on the server's positive location; the PDF stays unverified.
          page_verification_status: "PAGE_LOCATED", original_pdf_quote_status: "UNVERIFIED",
        } }),
        finding(1, { risk: {
          title: "Synthetic cost exposure", description: "Retention impact",
          category: "BUDGET", severity: "UNASSESSED", source_quote_status: "NOT_FOUND_IN_DOCUMENT",
          source_quote: "Never display this as an exact quote",
        } }),
      ],
    }));
  });

  it("groups findings by proposed business area, while retaining individual decision controls", async () => {
    renderPanel();
    expect(await screen.findByRole("heading", { name: "Presupuesto" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Plazo" })).toBeInTheDocument();
    expect(screen.getByTestId("finding-0")).toHaveTextContent("Synthetic schedule exposure");
    expect(screen.getByTestId("finding-1")).toHaveTextContent("Synthetic cost exposure");
    expect(screen.getByTestId("finding-action-0-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-action-1-CONFIRMED")).toBeDisabled();
    expect(screen.getByTestId("finding-action-1-DISMISSED")).toBeEnabled();
    expect(record).not.toHaveBeenCalled();
  });

  it("preserves proposed page as unverified and never promotes a missing quote", async () => {
    renderPanel();
    await screen.findByTestId("finding-0");
    expect(screen.getByTestId("finding-original-location-0")).toHaveTextContent("pág. 9");
    expect(screen.getByTestId("finding-evidence-badge-0").textContent).toBe("Cita encontrada en el texto · pág. 9 por confirmar");
    expect(screen.getByTestId("finding-evidence-badge-0")).toHaveAttribute("title", expect.stringContaining("no se ha comprobado"));
    expect(screen.getByTestId("finding-evidence-badge-1")).toHaveTextContent("Cita no localizada");
    expect(screen.queryByText("Never display this as an exact quote")).not.toBeInTheDocument();
  });
});


describe("A30b compact review for C1", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.orgId = "o";
    auth.userId = "u";
    auth.isLoaded = true;
    record.mockResolvedValue({ event_id: "e", ledger_revision: 1, replayed: false });
  });

  const syntheticFindings = (count: number) => Array.from({ length: count }, (_, ordinal) => {
    const original = finding(ordinal);
    return {
      ...original,
      finding_id: ordinal.toString(16).padStart(64, "0"),
      source_item_id: `risk-sha256:${ordinal.toString(16).padStart(64, "0")}`,
      risk: {
        ...original.risk,
        severity: null,
        severity_proposed: ordinal % 2 === 0 ? "HIGH" : null,
        category: ordinal % 3 === 0 ? "COST" : "TIME",
        page_number: ordinal + 1,
      },
    };
  });

  it.each([40, 142])("mounts a bounded list and only one detail for %i findings", async (count) => {
    list.mockResolvedValue(view({ findings: syntheticFindings(count) }));
    renderPanel();
    await screen.findByTestId("compact-findings");
    expect(screen.getByTestId("compact-findings-progress")).toHaveTextContent(`0 de ${count} decididos`);
    expect(screen.getAllByTestId(/^compact-open-/)).toHaveLength(25);
    expect(screen.queryAllByTestId("compact-expanded-detail")).toHaveLength(0);
    const first = screen.getAllByTestId(/^compact-open-/)[0];
    await userEvent.click(first);
    expect(screen.getAllByTestId("compact-expanded-detail")).toHaveLength(1);
    expect(screen.getAllByTestId(/^finding-source-comparison-/)).toHaveLength(1);
    const action = screen.getByRole("button", { name: /Confirmar hallazgo/i });
    expect(action).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /Cita de origen comparada/i }));
    expect(action).toBeEnabled();
    // Keyboard navigation is scoped to the row button, not the reviewer checkbox.
    first.focus();
    await userEvent.keyboard("{ArrowDown}");
    expect(screen.getAllByTestId(/^compact-open-/)[1]).toHaveFocus();
    expect(screen.getAllByTestId("compact-expanded-detail")).toHaveLength(1);
    expect(screen.getByRole("button", { name: /Confirmar hallazgo/i })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Siguiente página" }));
    expect(screen.getAllByTestId(/^compact-open-/).length).toBeLessThanOrEqual(25);
    expect(screen.queryAllByTestId("compact-expanded-detail")).toHaveLength(0);
  });

  it("filters by proposed severity and area without changing the full decision count or final gate", async () => {
    const findings = syntheticFindings(142);
    findings[0] = {
      ...findings[0],
      current: { action: "CONFIRMED", reason: null } as unknown as typeof findings[0]["current"],
    };
    list.mockResolvedValue(view({ findings }));
    const readiness = vi.fn();
    renderPanel(readiness);
    await screen.findByTestId("compact-findings");
    expect(screen.getByTestId("compact-findings-progress")).toHaveTextContent("1 de 142 decididos");
    // Odd synthetic findings carry no proposal: they read "Sin evaluar", never a severity.
    const rows = screen.getAllByTestId(/^compact-open-/);
    const unassessed = rows.filter((row) => row.textContent?.includes("Sin evaluar"));
    const proposedHigh = rows.filter((row) => row.textContent?.includes("Severidad propuesta (IA): ALTA"));
    expect(unassessed.length).toBeGreaterThan(0);
    expect(proposedHigh.length).toBeGreaterThan(0);
    expect(unassessed.length + proposedHigh.length).toBe(rows.length);
    for (const row of unassessed) expect(row).not.toHaveTextContent(/Severidad propuesta|Severidad informada/);
    await userEvent.selectOptions(screen.getByLabelText("Filtrar por severidad"), "ALTA");
    await userEvent.selectOptions(screen.getByLabelText("Filtrar por área"), "Presupuesto");
    await userEvent.selectOptions(screen.getByLabelText("Filtrar por decisión"), "CONFIRMED");
    expect(screen.getAllByTestId(/^compact-open-/)).toHaveLength(1);
    expect(screen.getByTestId("compact-open-0")).toHaveTextContent("Severidad propuesta (IA): ALTA");
    expect(screen.getByTestId("compact-findings-progress")).toHaveTextContent("1 de 142 decididos");
    expect(readiness).toHaveBeenLastCalledWith(false);
    await userEvent.click(screen.getByRole("button", { name: "Siguiente pendiente" }));
    expect(screen.getByLabelText("Filtrar por decisión")).toHaveValue("ALL");
    expect(screen.getAllByTestId("compact-expanded-detail")).toHaveLength(1);
    expect(screen.getByRole("button", { name: /Confirmar hallazgo/i })).toBeDisabled();
    expect(readiness).toHaveBeenLastCalledWith(false);
  });

  it("finds the first undecided item outside the first page without approving anything", async () => {
    const findings = syntheticFindings(142).map((entry, ordinal) => ({
      ...entry,
      risk: { ...entry.risk, category: "TIME" },
      current: ordinal < 26 ? { action: "CONFIRMED", reason: null } : null,
    }));
    list.mockResolvedValue(view({ findings }));
    const readiness = vi.fn();
    renderPanel(readiness);
    await screen.findByTestId("compact-findings");
    expect(screen.getByTestId("compact-findings-progress")).toHaveTextContent("26 de 142 decididos");
    await userEvent.click(screen.getByRole("button", { name: "Siguiente pendiente" }));
    expect(screen.getByTestId("compact-open-26")).toHaveFocus();
    expect(screen.getByTestId("compact-open-26")).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: /Confirmar hallazgo/i })).toBeDisabled();
    expect(readiness).toHaveBeenLastCalledWith(false);
    expect(record).not.toHaveBeenCalled();
  });

  it("crosses page boundaries by keyboard and never enables confirmation without a literal citation", async () => {
    const findings = syntheticFindings(142).map((entry) => ({
      ...entry, risk: { ...entry.risk, category: "TIME", source_quote_status: "NOT_FOUND_IN_DOCUMENT" },
    }));
    list.mockResolvedValue(view({ findings }));
    renderPanel();
    await screen.findByTestId("compact-findings");
    const last = screen.getByTestId("compact-open-24");
    last.focus();
    await userEvent.keyboard("j");
    expect(screen.getByTestId("compact-open-25")).toHaveFocus();
    expect(screen.getByTestId("compact-evidence-25")).toHaveTextContent("Cita no localizada");
    expect(screen.getByRole("button", { name: /Confirmar hallazgo/i })).toBeDisabled();
    expect(screen.queryByRole("checkbox", { name: /Cita de origen comparada/i })).not.toBeInTheDocument();
    await userEvent.keyboard("k");
    expect(screen.getByTestId("compact-open-24")).toHaveFocus();
  });
});

/** JV1-F1: global-review findings in the Revisión — severity-then-control order, only those that need a decision. */
function gFinding(ordinal: number, severity: string, control: string, type = "RIESGO", extra: Record<string, unknown> = {}) {
  return {
    ordinal,
    source_item_id: `risk-sha256:${String(ordinal).repeat(64)}`,
    finding_id: `f${ordinal}`.padEnd(64, "0"),
    risk: {
      title: `Hallazgo ${ordinal}`,
      description: `Resumen ${ordinal}. Más detalle.`,
      severity_proposed: severity,
      severity_status: "PROPOSED_UNVALIDATED",
      finding_type: type,
      epc_control_id: control,
      negotiation_ask: `Pedir ${ordinal}`,
      verification_citations: [
        { text: `cita ${ordinal}`, status: "VERIFIED_EXACT", claimed_page: 3, actual_page: 3, original_spans: [] },
      ],
      ...extra,
    },
    current: null,
    history: [],
  };
}
const gView = (findings: unknown[]) => ({
  review_row_id: ROW,
  artifact_id: "123e4567-e89b-42d3-a456-426614174001",
  artifact_version: 2,
  artifact_hash: "a".repeat(64),
  document_revision_id: "123e4567-e89b-42d3-a456-426614174002",
  generation: 3,
  fencing_token: 10,
  ledger_revision: 0,
  findings,
  decision_scope: "PROVISIONAL_REVIEWER_INTENT",
  final_approval: "SEPARATE_ACT",
});

function renderGlobalPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ReviewFindingsPanel reviewRowId={ROW} projectId="p1" documentId="doc-1" />
    </QueryClientProvider>,
  );
}

describe("ReviewFindingsPanel — global-review findings", () => {
  beforeEach(() => vi.clearAllMocks());

  it("shows decision-required findings first, ordered by severity then control, with ask and quote", async () => {
    list.mockResolvedValue(gView([
      gFinding(0, "LOW", "EPC-01"),                      // hidden: low, risk, verified
      gFinding(1, "HIGH", "EPC-09"),                     // hidden: high but verified RIESGO
      gFinding(2, "CRITICAL", "EPC-05"),                 // shown: critical
      gFinding(3, "MEDIUM", "EPC-02", "INCOHERENCIA"),   // shown: discrepancy
      gFinding(4, "LOW", "EPC-03", "RIESGO", {           // shown: unverified quote
        verification_citations: [{ text: "x", status: "NOT_VERIFIED", claimed_page: 8, actual_page: null, original_spans: [] }],
      }),
      gFinding(5, "CRITICAL", "EPC-02"),                 // shown: critical, earlier control than finding 2
    ]));
    renderGlobalPanel();
    await screen.findByTestId("finding-pilot-5");

    const primary = within(screen.getByTestId(`review-findings-${ROW}`)).getAllByTestId(/^finding-pilot-\d+$/)
      .filter((node) => !node.closest("details"))
      .map((node) => node.getAttribute("data-testid"));
    expect(primary).toEqual(["finding-pilot-5", "finding-pilot-2", "finding-pilot-3", "finding-pilot-4"]);
    // The rest is not hidden: it sits in a collapsed section because the server still requires it.
    const others = screen.getByTestId(`review-findings-others-${ROW}`);
    expect(others.tagName).toBe("DETAILS");
    expect(others).not.toHaveAttribute("open");
    expect(others).toHaveTextContent("Otros hallazgos (requeridos por la versión actual del servidor) · 2");
    expect(within(others).getByTestId("finding-pilot-0")).toBeInTheDocument();
    expect(within(others).getByTestId("finding-pilot-1")).toBeInTheDocument();

    expect(screen.getByTestId("finding-control-5")).toHaveTextContent("Pagos, hitos, retenciones y garantía de cobro (EPC-02)");
    expect(screen.getByTestId("finding-ask-5")).toHaveTextContent("Qué pedir: Pedir 5");
    const quote = screen.getByTestId("finding-pilot-quote-5-0");
    expect(quote).toHaveTextContent("pág. 3");
    expect(within(quote).getByRole("link", { name: "Ver en el documento" }).getAttribute("href"))
      .toContain("/projects/p1/evidence?documentId=doc-1&page=3&finding=" + "f5".padEnd(64, "0") + "&q=0");
    expect(screen.getByTestId("finding-pilot-quote-4-0")).toHaveTextContent("Cita no verificada");

    expect(screen.getByTestId(`review-findings-focus-${ROW}`)).toHaveTextContent("Los otros 2 cuentan hoy para la aprobación final");
    expect(screen.getByRole("heading", { name: "Gravedad crítica" })).toBeInTheDocument();
  });

  it("keeps the non-decision findings reachable in the collapsed section and still counts them for approval", async () => {
    list.mockResolvedValue(gView([gFinding(0, "LOW", "EPC-01"), gFinding(1, "CRITICAL", "EPC-05")]));
    renderGlobalPanel();
    await screen.findByTestId("finding-pilot-1");
    const others = screen.getByTestId(`review-findings-others-${ROW}`);
    expect(within(others).getByTestId("finding-pilot-0")).toBeInTheDocument();
    expect(screen.getByTestId(`review-findings-progress-${ROW}`)).toHaveTextContent("0/2 confirmados");
  });

  it("shows no English text or raw enums in the global-review panel", async () => {
    list.mockResolvedValue(gView([gFinding(0, "LOW", "EPC-01"), gFinding(1, "CRITICAL", "EPC-05"), gFinding(2, "MEDIUM", "EPC-02", "INCOHERENCIA")]));
    renderGlobalPanel();
    await screen.findByTestId("finding-pilot-1");
    expect(englishFindings(screen.getByTestId(`review-findings-${ROW}`))).toEqual([]);
  });
});
