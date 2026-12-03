import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, fireEvent } from "@/src/tests/test-utils";

const { apiGet, useParams } = vi.hoisted(() => ({
  apiGet: vi.fn(),
  useParams: vi.fn(() => ({ id: "project-synthetic", documentId: "document-synthetic" })),
}));

vi.mock("next/navigation", () => ({ useParams }));
vi.mock("@/lib/api/client", () => ({ apiClient: { get: apiGet } }));

import N4FindingsPage from "./page";

const proposed = (index: number, exact = true) => ({
  finding_key: "synthetic-risk-" + index,
  window_ordinal: index % 2,
  title: "Risk " + index,
  interpretation: "This is a synthetic contract analysis " + index + ". " + "More detailed context. ".repeat(12),
  clause_ref: "2.5",
  source_quote: exact ? "Exact N2 evidence " + index : "Unverified candidate text",
  n2_quote_status: exact ? "N2_EXACT_MATCH" : "NOT_LOCATED",
  severity: "UNASSESSED",
  review_state: "PROPOSED",
  dimension: index % 2 === 0 ? "SCHEDULE" : "BUDGET",
  consequences: "Possible contractual consequences " + index,
  // #1339 projection: a source-bound physical page only with PAGE_LOCATED; the PDF stays UNVERIFIED.
  page_start: index === 0 ? 12 : null,
  page_end: index === 0 ? 12 : null,
  page_status: index === 0 ? "PAGE_LOCATED" : "PAGE_UNRESOLVED",
  original_pdf_quote_status: "UNVERIFIED",
});
const response = (status = "PARTIAL_UNASSESSED") => ({
  status,
  run_id: "00000000-0000-4000-8000-000000000001",
  document_revision_id: "00000000-0000-4000-8000-000000000002",
  total_findings: 4,
  coverage: {
    total: 2, windows_with_result: 2, examined: 1, blocked: 1,
    windows: [
      { ordinal: 0, status: "BLOCKED", blocked_reason: "REFERENCES_UNRESOLVED",
        unresolved_refs: ["Synthetic Annex C"], has_result: true },
      { ordinal: 1, status: "EXAMINED", blocked_reason: null,
        unresolved_refs: [], has_result: true },
    ],
  },
  findings: [proposed(0), proposed(1, false), proposed(2), proposed(3)],
});

describe("JV1-A21 business-facing provisional findings (synthetic; no HITL)", () => {
  beforeEach(() => {
    apiGet.mockReset();
    useParams.mockReturnValue({ id: "project-synthetic", documentId: "document-synthetic" });
  });
  afterEach(() => vi.clearAllMocks());

  it("groups proposed findings by business area, without claiming severity or approvals", async () => {
    apiGet.mockResolvedValue({ data: response() });
    render(<N4FindingsPage />);
    expect(await screen.findAllByTestId("n4-proposed-finding")).toHaveLength(4);
    expect(screen.getByRole("heading", { name: /schedule/i })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /budget/i })).toBeInTheDocument();
    expect(screen.getAllByTestId("n4-severity").map((badge) => badge.textContent)).toEqual(
      ["Sin evaluar", "Sin evaluar", "Sin evaluar", "Sin evaluar"],
    );
    expect(screen.queryByText(/Severidad propuesta/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /approve|reject/i })).not.toBeInTheDocument();
    expect(apiGet).toHaveBeenCalledWith(
      "/projects/project-synthetic/documents/document-synthetic/n4-findings",
      { params: { offset: 0, limit: 100 } },
    );
  });

  it("labels the AI-proposed severity as unvalidated and otherwise shows Sin evaluar", async () => {
    const cases: Array<[unknown, unknown, string]> = [
      ["CRITICAL", "PROPOSED_UNVALIDATED", "Severidad propuesta (IA): CRÍTICA"],
      ["HIGH", "PROPOSED_UNVALIDATED", "Severidad propuesta (IA): ALTA"],
      ["MEDIUM", "PROPOSED_UNVALIDATED", "Severidad propuesta (IA): MEDIA"],
      ["LOW", "PROPOSED_UNVALIDATED", "Severidad propuesta (IA): BAJA"],
      // A value the server did not mark as a proposal is never shown.
      ["HIGH", "UNASSESSED", "Sin evaluar"],
      ["HIGH", undefined, "Sin evaluar"],
      [null, "UNASSESSED", "Sin evaluar"],
      ["SEVERE", "PROPOSED_UNVALIDATED", "Sin evaluar"],
    ];
    const result = response();
    result.total_findings = cases.length;
    result.findings = cases.map(([value, status], index) => ({
      ...proposed(index), severity_proposed: value, severity_status: status,
    })) as typeof result.findings;
    apiGet.mockResolvedValue({ data: result });
    render(<N4FindingsPage />);
    await screen.findAllByTestId("n4-proposed-finding");
    const byTitle = (index: number) => screen.getByRole("heading", { name: "Risk " + index })
      .closest("article") as HTMLElement;
    cases.forEach(([, , label], index) => {
      const badge = byTitle(index).querySelector("[data-testid='n4-severity']") as HTMLElement;
      expect(badge.textContent).toBe(label);
      if (label === "Sin evaluar") expect(badge).not.toHaveAttribute("title");
      else expect(badge).toHaveAttribute("title", expect.stringMatching(/sin validar/i));
    });
    // The validated severity stays unassessed: no bare level is presented as confirmed.
    expect(screen.queryByText(/^(Alta|Media|Baja|Crítica|ALTA|MEDIA|BAJA|CRÍTICA)$/)).not.toBeInTheDocument();
    expect(screen.getAllByText("Proposed, not approved")).toHaveLength(cases.length);
    expect(screen.queryByRole("button", { name: /approve|reject/i })).not.toBeInTheDocument();
  });

  it("exposes gaps clearly and never offers a fictitious retry or manual closure", async () => {
    apiGet.mockResolvedValue({ data: response() });
    render(<N4FindingsPage />);
    const banner = await screen.findByTestId("n4-coverage");
    expect(banner).toHaveTextContent(/1 section.*blocked/i);
    expect(screen.getByTestId("n4-unresolved-refs")).toHaveTextContent("Synthetic Annex C");
    expect(screen.getByRole("button", { name: /retry failed sections/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /close gap manually/i })).toBeDisabled();
    expect(screen.getByText(/these actions require a verified server workflow/i)).toBeInTheDocument();
    expect(apiGet).toHaveBeenCalledTimes(1);
  });

  it("lists a BLOCKED section even without a reason or reference metadata", async () => {
    const incomplete = response();
    incomplete.coverage.windows[0] = {
      ordinal: 0, status: "BLOCKED", blocked_reason: null,
      unresolved_refs: [], has_result: true,
    };
    apiGet.mockResolvedValue({ data: incomplete });
    render(<N4FindingsPage />);

    const banner = await screen.findByTestId("n4-coverage");
    expect(banner).toHaveTextContent(/1 section.*blocked/i);
    const pending = screen.getAllByTestId("n4-unresolved");
    expect(pending).toHaveLength(1);
    expect(pending[0]).toHaveTextContent("Sección 1 de 2. Sección no analizada: Motivo no informado");
    expect(pending[0]).toHaveTextContent(/Reintento pendiente del flujo autorizado/i);
    expect(screen.getByRole("button", { name: /retry failed sections/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /close gap manually/i })).toBeDisabled();
  });

  it("distinguishes a human-waived gap without inventing evidence or retrying", async () => {
    const result = response();
    result.coverage.windows[0] = {
      ordinal: 0, status: "BLOCKED", blocked_reason: "HUMAN_WAIVED_GAP",
      unresolved_refs: [], has_result: false,
    };
    result.coverage.windows_with_result = 1;
    apiGet.mockResolvedValue({ data: result });
    render(<N4FindingsPage />);
    const waiver = await screen.findByTestId("n4-human-waiver-summary");
    expect(waiver).toHaveTextContent(/Dispensada por una persona; no examinada por la IA/i);
    expect(waiver).toHaveTextContent(/revisión autorizada/i);
    expect(screen.getByTestId("n4-coverage")).toHaveTextContent(/1 section.*blocked/i);
    expect(screen.getByTestId("n4-coverage-counts")).toHaveTextContent(/1 sections examined/i);
    expect(screen.getByTestId("n4-coverage-counts")).toHaveTextContent(/1 sections not AI-examined/i);
    expect(screen.queryByRole("button", { name: /retry section 1 of 2/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry failed sections/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /close gap manually/i })).toBeDisabled();
    expect(apiGet).toHaveBeenCalledTimes(1);
  });

  it("puts source and full interpretation behind disclosure, and labels page as unverified", async () => {
    apiGet.mockResolvedValue({ data: response() });
    render(<N4FindingsPage />);
    const cards = await screen.findAllByTestId("n4-proposed-finding");
    // Group order is alphabetical; locate by synthetic title rather than relying on response order.
    const scheduled = cards.find((card) => card.textContent?.includes("Risk 0"))!;
    const budget = cards.find((card) => card.textContent?.includes("Risk 1"))!;
    expect(scheduled).toHaveTextContent("pág. 12");
    expect(scheduled).toHaveTextContent(/sugerida/i);
    expect(budget).toHaveTextContent(/Cita no localizada/i);
    expect(budget).toHaveTextContent(/Consecuencias/i);
    const evidence = scheduled.querySelector("details")!;
    expect(evidence).not.toHaveAttribute("open");
    fireEvent.click(evidence.querySelector("summary")!);
    expect(evidence).toHaveAttribute("open");
    expect(screen.getByText("Exact N2 evidence 0")).toBeInTheDocument();
    fireEvent.click(budget.querySelector("summary")!);
    expect(screen.queryByText("Unverified candidate text")).not.toBeInTheDocument();
    expect(budget).toHaveTextContent(/Cita no localizada/i);
  });

  it("shows reserved and observed models separately, including unknown usage", async () => {
    apiGet.mockResolvedValue({ data: {
      ...response(), model_attempts: [
        { window_ordinal: 0, reserved_model: "claude-sonnet-4-6", observed_model: "gpt-4.1",
          observed_provider: "openai", receipt_status: "SETTLED" },
        { window_ordinal: 1, reserved_model: "gpt-4.1", observed_model: null,
          observed_provider: null, receipt_status: "UNKNOWN" },
      ],
    } });
    render(<N4FindingsPage />);
    const models = await screen.findByTestId("n4-model-attempts");
    fireEvent.click(screen.getByText("Model usage by section"));
    expect(models).toHaveTextContent("Reserved model: claude-sonnet-4-6");
    expect(models).toHaveTextContent("Observed model: gpt-4.1");
    expect(models).toHaveTextContent("Observed model: Not reported");
    expect(models).toHaveTextContent("Receipt: UNKNOWN");
  });

  it("reports blocked and not AI-examined separately for a pinned, consistent run", async () => {
    const data = response();
    data.coverage.windows[1] = { ordinal: 1, status: "PENDING", blocked_reason: null, unresolved_refs: [], has_result: false };
    data.coverage.examined = 0;
    data.coverage.windows_with_result = 1;
    apiGet.mockResolvedValue({ data });
    render(<N4FindingsPage />);
    const counts = await screen.findByTestId("n4-coverage-counts");
    expect(counts).toHaveTextContent("1 sections blocked");
    expect(counts).toHaveTextContent("2 sections not AI-examined");
  });

  it.each(["identity", "duplicate", "count", "absent"])("withholds counts for invalid coverage: %s", async (defect) => {
    const data = response();
    if (defect === "identity") data.document_revision_id = "";
    if (defect === "duplicate") data.coverage.windows[1].ordinal = 0;
    if (defect === "count") data.coverage.examined = 2;
    apiGet.mockResolvedValue({ data: defect === "absent" ? { ...data, coverage: null } : data });
    render(<N4FindingsPage />);
    expect(await screen.findByTestId("n4-coverage-unknown")).toHaveTextContent("Coverage UNKNOWN");
    expect(screen.queryByTestId("n4-coverage-counts")).not.toBeInTheDocument();
  });

  it("does not misrepresent absent results as zero contractual risks", async () => {
    apiGet.mockResolvedValue({ data: { status: "RESULTS_NOT_AVAILABLE", findings: [],
      total_findings: null, coverage: null } });
    render(<N4FindingsPage />);
    expect(await screen.findByTestId("n4-not-run")).toHaveTextContent(/does not mean zero risks/i);
    expect(screen.queryByTestId("n4-proposed-finding")).not.toBeInTheDocument();
  });

  it("fails closed on a superseded revision or denied tenant access", async () => {
    apiGet.mockRejectedValue(new Error("404"));
    render(<N4FindingsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/unavailable or document revision superseded/i);
    expect(screen.queryByRole("button", { name: /approve|reject/i })).not.toBeInTheDocument();
  });

  it("reloads the read-only evidence on remount, preserving server authority", async () => {
    apiGet.mockResolvedValue({ data: response() });
    const first = render(<N4FindingsPage />);
    await screen.findByTestId("n4-coverage");
    first.unmount();
    render(<N4FindingsPage />);
    await screen.findByTestId("n4-coverage");
    await waitFor(() => expect(apiGet).toHaveBeenCalledTimes(2));
  });

  it("identifies each missing section and its unavailable retry by an accessible name", async () => {
    const result = response();
    result.coverage.windows[1] = { ordinal: 1, status: "PENDING", blocked_reason: null, unresolved_refs: [], has_result: false };
    result.coverage.examined = 0;
    result.coverage.windows_with_result = 1;
    apiGet.mockResolvedValue({ data: result });
    render(<N4FindingsPage />);
    expect(await screen.findByRole("button", { name: /retry section 1 of 2/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /retry section 2 of 2/i })).toBeDisabled();
    expect(apiGet).toHaveBeenCalledTimes(1);
  });

  it("explicitly labels N2-only citations, never upgrading a proposed page to verified PDF", async () => {
    apiGet.mockResolvedValue({ data: response() });
    render(<N4FindingsPage />);
    const cards = await screen.findAllByTestId("n4-proposed-finding");
    const card = cards.find(c => c.textContent?.includes("Risk 0"))!;
    expect(card).toHaveTextContent("Cita literal verificada en el texto analizado");
    expect(card).not.toHaveTextContent("Cita verificada en el PDF");
  });

  it("#1339 fields: shows a located physical page (or range) as suggested, never as PDF verification", async () => {
    const result = response();
    result.findings[0] = { ...proposed(0), page_start: 12, page_end: 13, page_status: "PAGE_LOCATED" };
    apiGet.mockResolvedValue({ data: result });
    render(<N4FindingsPage />);
    const badges = await screen.findAllByTestId("n4-evidence-badge");
    expect(badges.map((badge) => badge.textContent)).toContain("Cita literal verificada en el texto analizado · pág. 12–13 (sugerida)");
    expect(badges.some((badge) => badge.textContent?.includes("Cita verificada en el PDF"))).toBe(false);
  });

  it("#1339 fields: a page number without PAGE_LOCATED, or only legacy page fields, is never shown", async () => {
    const result = response();
    const withoutPageStatus = (index: number, extra: object) => {
      const { page_status: _omitted, ...rest } = { ...proposed(index), ...extra };
      return rest as unknown as ReturnType<typeof proposed>;
    };
    result.findings = [
      { ...proposed(0), page_start: 12, page_end: 12, page_status: "PAGE_UNRESOLVED" },
      withoutPageStatus(2, { page_start: 7, page_end: 7 }),
      withoutPageStatus(3, { page_start: null, page_end: null, page_number: 9, page_verification_status: "PAGE_LOCATED" }),
    ];
    apiGet.mockResolvedValue({ data: result });
    render(<N4FindingsPage />);
    const badges = await screen.findAllByTestId("n4-evidence-badge");
    expect(badges).toHaveLength(3);
    for (const badge of badges) expect(badge.textContent).toBe("Cita literal verificada en el texto analizado");
  });

});
