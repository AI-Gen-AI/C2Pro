/**
 * Test Suite ID: TS-P0C-WHAT-CHANGED-UI-002
 * Change evidence never presents an inferred or ambiguous clause pairing as an established
 * modification: a change that needs review says so, with the reason the pairing was proposed.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@/src/tests/test-utils";

const apiClientGetMock = vi.fn();

let searchParams = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "proj_1", documentId: "doc_1", revisionId: "rev_2" }),
  useSearchParams: () => searchParams,
}));

vi.mock("@/lib/api/client", () => ({
  apiClient: {
    get: (...args: unknown[]) => apiClientGetMock(...args),
  },
}));

import ChangeDetailPage from "./page";

function detail(changes: Array<Record<string, unknown>>, state = "ready", extra: Record<string, unknown> = {}) {
  apiClientGetMock.mockResolvedValue({
    data: {
      state,
      change_cause: "BUSINESS_STATE_CHANGED",
      confidence: state === "ready" ? 1 : 0.82,
      evidence_refs: [],
      changes,
      ...extra,
    },
  });
}

const modified = {
  change_type: "modified",
  anchor: "3",
  semantic_summary: "clause 3 text modified",
  before: { full_text: "3. Penalties are 0.5% per day." },
  after: { full_text: "3. Penalties are 1.0% per day." },
  needs_review: false,
  match_basis: "source_identifier",
};

function impact(assessment: Record<string, unknown>) {
  return {
    change_index: 0,
    change_type: "modified",
    source: { entity_type: "clause", entity_id: "c-1", document_id: "doc_1", revision_id: "rev_1", evidence: [] },
    assessment,
  };
}

function target(entity_type: string, potentially_stale: boolean | null = null) {
  return { entity_type, entity_id: `${entity_type}-1`, label: entity_type, status: null, potentially_stale };
}

describe("ChangeDetailPage — trust state of each change", () => {
  beforeEach(() => {
    apiClientGetMock.mockReset();
  });

  it("marks a similarity-proposed pairing as needing review and explains why", async () => {
    detail(
      [
        {
          change_type: "modified",
          anchor: "AUTO-003",
          semantic_summary: "clause AUTO-003 text modified",
          before: { full_text: "Delay penalties are 0.5% per day." },
          after: { full_text: "Delay penalties are 1.0% per day." },
          needs_review: true,
          match_basis: "similarity_candidate",
          match_rationale: "proposed by text similarity 0.82; identity is not established",
        },
      ],
      "needs_review",
    );

    render(<ChangeDetailPage />);

    const change = within(await screen.findByTestId("change-0"));
    expect(change.getByText("Requiere revisión")).toBeInTheDocument();
    expect(change.getByText(/no está claro qué cláusula/i)).toBeInTheDocument();
    expect(screen.getByTestId("change-detail-state")).toHaveTextContent("Requiere revisión");
  });

  it("does not flag a deterministic change", async () => {
    detail([
      {
        change_type: "modified",
        anchor: "3",
        semantic_summary: "clause 3 text modified",
        before: { full_text: "3. Penalties are 0.5% per day." },
        after: { full_text: "3. Penalties are 1.0% per day." },
        needs_review: false,
        match_basis: "source_identifier",
        match_rationale: "source identifier 3 appears once in each revision",
      },
    ]);

    render(<ChangeDetailPage />);

    const change = within(await screen.findByTestId("change-0"));
    expect(change.queryByText("Requiere revisión")).not.toBeInTheDocument();
    expect(screen.queryByTestId("change-detail-state")).not.toBeInTheDocument();
  });

  it("labels impact status and counts potentially stale alerts without changing them", async () => {
    detail([modified], "ready", {
      impacts: [
        impact({
          status: "CONFIRMED",
          confidence: 1,
          reason: null,
          items: [
            { target: target("alert", true), relationship: { kind: "direct", via: "alerts.source_clause_id" }, status: "CONFIRMED", confidence: 1 },
            { target: target("wbs_node"), relationship: { kind: "indirect", via: "raci" }, status: "CANDIDATE", confidence: null },
          ],
        }),
      ],
    });

    render(<ChangeDetailPage />);

    const change = within(await screen.findByTestId("change-0"));
    expect(change.getByTestId("change-impact-0")).toHaveTextContent("Impacto confirmado");
    expect(change.getByTestId("change-impact-0")).toHaveTextContent("2 elementos vinculados");
    expect(change.getByTestId("change-impact-0")).toHaveTextContent("1 alerta puede estar desactualizada");
  });

  it("states an unknown impact with its reason and no fabricated targets", async () => {
    detail([modified], "ready", {
      impacts: [impact({ status: "UNKNOWN", confidence: null, reason: "no persisted relationship to any project entity", items: [] })],
    });

    render(<ChangeDetailPage />);

    const panel = within(await screen.findByTestId("change-impact-0"));
    expect(panel.getByText("Impacto desconocido")).toBeInTheDocument();
    expect(panel.getByText(/no se conoce ninguna relación guardada/i)).toBeInTheDocument();
    expect(panel.queryByText(/elementos vinculados/)).not.toBeInTheDocument();
  });

  it("labels the revision projection as provisional and never as the trusted score", async () => {
    detail([modified], "ready", {
      projection: {
        basis: "projected",
        status: "provisional",
        trusted_score: 70,
        projected_score: 64,
        projected_delta: -6,
        qualification: "provisional_unverified_temporal_identity",
        confidence: null,
      },
    });

    render(<ChangeDetailPage />);

    const projection = await screen.findByTestId("change-detail-projection");
    expect(projection).toHaveTextContent("Coherencia proyectada (provisional)");
    expect(projection).toHaveTextContent("64");
    expect(projection).toHaveTextContent("No se ha confirmado que las cláusulas comparadas correspondan entre sí.");
  });

  it("explains a legacy-matcher comparison", async () => {
    detail([{ ...modified, match_basis: undefined }], "needs_review", {
      legacy_matcher: true,
      matcher_status: "legacy",
      qualification_reason: "Compared by an older matcher (p0c-structural-l1-v1).",
    });

    render(<ChangeDetailPage />);

    expect(await screen.findByTestId("change-detail-qualification")).toHaveTextContent(/comparación con un método anterior/i);
  });
});

describe("ChangeDetailPage — current vs historical, trust and materialization (C3b-2)", () => {
  beforeEach(() => {
    apiClientGetMock.mockReset();
    searchParams = new URLSearchParams();
  });

  it("states that a governance-qualified materialization applied only authorized effects", async () => {
    detail([modified], "ready", {
      event_id: "evt-v2",
      effective: true,
      derivation: "original",
      revision_status: {
        status: "available",
        trust_state: "trusted",
        is_current: true,
        current_revision_id: "rev_2",
        current_basis: "trusted",
        materialization: {
          state: "materialized",
          scope: "governance_authorized_effects_applied",
          qualifications: ["WBS_GOVERNANCE_REQUIRED", "RISK_ALERT_RECONCILIATION_REQUIRED"],
          deferred_effects: { wbs: { qualification: "WBS_GOVERNANCE_REQUIRED" } },
        },
      },
    });

    render(<ChangeDetailPage />);

    const status = within(await screen.findByTestId("revision-status"));
    expect(status.getByText("Versión vigente aprobada")).toBeInTheDocument();
    expect(status.getByText("Aprobada")).toBeInTheDocument();
    expect(status.getByTestId("revision-materialization")).toHaveTextContent(
      "Se aplicaron todos los efectos autorizados.",
    );
    expect(status.getByTestId("revision-qualification-WBS_GOVERNANCE_REQUIRED")).toHaveTextContent(
      /no forma parte del desglose oficial/i,
    );
    expect(status.getByTestId("revision-qualification-RISK_ALERT_RECONCILIATION_REQUIRED")).toBeInTheDocument();
    expect(screen.queryByTestId("change-detail-historical")).not.toBeInTheDocument();
  });

  it("S6 — never labels an unresolved is_current revision as canonical", async () => {
    detail([modified], "ready", {
      revision_status: {
        status: "available",
        trust_state: "trusted",
        is_current: true,
        current_basis: "unresolved",
        current_revision_id: "rev_2",
      },
    });
    render(<ChangeDetailPage />);
    const status = within(await screen.findByTestId("revision-status"));
    expect(status.getByTestId("revision-currency")).toHaveTextContent("No se ha confirmado qué versión está vigente");
    expect(status.getByTestId("revision-authority-warning")).toHaveTextContent(
      /no se ha verificado cuál es la versión vigente/i,
    );
    expect(status.queryByText("Versión vigente aprobada")).not.toBeInTheDocument();
  });

  it("S6 — an isolated single revision is not proof of approval", async () => {
    detail([modified], "ready", {
      revision_status: {
        status: "available",
        trust_state: "trusted",
        is_current: true,
        current_basis: "single_revision",
      },
    });
    render(<ChangeDetailPage />);
    const status = within(await screen.findByTestId("revision-status"));
    expect(status.getByTestId("revision-currency")).toHaveTextContent("No se ha confirmado qué versión está vigente");
    expect(status.queryByText("Versión vigente aprobada")).not.toBeInTheDocument();
  });

  it("S6 — a proposed B cannot present as canonical even with a stale positive current flag", async () => {
    detail([modified], "ready", {
      revision_status: {
        status: "available",
        trust_state: "proposed",
        is_current: true,
        current_basis: "trusted",
        current_revision_id: "rev_1",
      },
    });
    render(<ChangeDetailPage />);
    const status = within(await screen.findByTestId("revision-status"));
    expect(status.getByTestId("revision-currency")).toHaveTextContent("No se ha confirmado qué versión está vigente");
    expect(status.getByText(/sigue vigente la versión aprobada anterior/i)).toBeInTheDocument();
  });

  it("never presents a proposed revision as current", async () => {
    detail([modified], "ready", {
      revision_status: { status: "available", trust_state: "proposed", is_current: false, current_revision_id: "rev_1", materialization: null },
    });

    render(<ChangeDetailPage />);

    const status = within(await screen.findByTestId("revision-status"));
    expect(status.getByText("No es la versión vigente")).toBeInTheDocument();
    expect(status.getByText(/sigue vigente la versión aprobada anterior/i)).toBeInTheDocument();
    expect(status.queryByTestId("revision-materialization")).not.toBeInTheDocument();
  });

  it("labels a superseded legacy comparison as historical and reads it by event id", async () => {
    searchParams = new URLSearchParams("event=evt-legacy");
    detail([modified], "needs_review", {
      event_id: "evt-legacy",
      effective: false,
      derivation: "original",
      superseded_by_event_id: "evt-recomputed",
      matcher_status: "legacy",
      history: [
        { event_id: "evt-legacy", event_type: "revision.changed", derivation: "original", effective: false, provenance: { diff_engine_version: "p0c-structural-l1-v1" } },
        { event_id: "evt-recomputed", event_type: "revision.recomputed", derivation: "recomputed", effective: true, provenance: { diff_engine_version: "p0c-structural-l1-v2" } },
      ],
    });

    render(<ChangeDetailPage />);

    const banner = within(await screen.findByTestId("change-detail-historical"));
    expect(banner.getByText(/histórico: reemplazado/i)).toBeInTheDocument();
    expect(banner.getByRole("link", { name: /ver el resultado vigente/i })).toHaveAttribute(
      "href",
      "/projects/proj_1/changes/doc_1/rev_2",
    );
    expect(apiClientGetMock).toHaveBeenCalledWith(
      "/projects/proj_1/documents/doc_1/changes/rev_2",
      { params: { event_id: "evt-legacy" } },
    );
    const history = within(screen.getByTestId("change-history"));
    expect(within(history.getByTestId("history-evt-recomputed")).getByText("Resultado actual")).toBeInTheDocument();
    expect(within(history.getByTestId("history-evt-legacy")).getByText("(mostrado)")).toBeInTheDocument();
  });

  it("explains a recomputed comparison and its provenance", async () => {
    detail([modified], "ready", {
      event_id: "evt-recomputed",
      effective: true,
      derivation: "recomputed",
      provenance: { recomputed_from_engine: "p0c-structural-l1-v1", diff_engine_version: "p0c-structural-l1-v2" },
    });

    render(<ChangeDetailPage />);

    const note = within(await screen.findByTestId("change-detail-recomputed"));
    expect(note.getByText(/comparación actualizada/i)).toBeInTheDocument();
    expect(note.getByText(/con el método actual y las mismas evidencias/i)).toBeInTheDocument();
  });

  it("reports an unavailable status instead of guessing", async () => {
    detail([modified], "ready", { revision_status: { status: "unavailable", is_current: false } });

    render(<ChangeDetailPage />);

    const status = within(await screen.findByTestId("revision-status"));
    expect(status.getByText("Estado de la versión no disponible.")).toBeInTheDocument();
    expect(status.queryByText("Versión vigente aprobada")).not.toBeInTheDocument();
  });

  it("never links a comparison superseded by a failed analysis back to itself", async () => {
    searchParams = new URLSearchParams("event=evt-old");
    detail([modified], "ready", {
      event_id: "evt-old",
      effective: false,
      superseded_by_event_id: "evt-failed",
      history: [
        { event_id: "evt-old", event_type: "revision.changed", derivation: "original", effective: false },
        { event_id: "evt-failed", event_type: "revision.analysis_failed", derivation: "original", effective: true },
      ],
    });

    render(<ChangeDetailPage />);

    const banner = within(await screen.findByTestId("change-detail-historical"));
    expect(banner.getByText(/un análisis posterior de esta versión falló/i)).toBeInTheDocument();
    expect(banner.queryByRole("link")).not.toBeInTheDocument();
  });
});

describe("ChangeDetailPage — clause differences and alert changes", () => {
  beforeEach(() => {
    apiClientGetMock.mockReset();
    searchParams = new URLSearchParams();
  });

  it("labels each change by type and shows the page of the clause", async () => {
    const where = (page: number) => ({ extracted_entities: { evidence_location: { page_number: page } } });
    detail([
      { change_type: "added", anchor: "7", before: null, after: { full_text: "7. Nueva cláusula.", ...where(3) } },
      { change_type: "removed", anchor: "5", before: { full_text: "5. Cláusula antigua.", ...where(2) }, after: null },
      { change_type: "modified", anchor: "3", before: { full_text: "a", ...where(1) }, after: { full_text: "b", ...where(2) } },
    ]);

    render(<ChangeDetailPage />);

    expect(await screen.findByTestId("change-type-0")).toHaveTextContent("Cláusula añadida");
    expect(screen.getByTestId("change-page-0")).toHaveTextContent("Página 3");
    expect(screen.getByTestId("change-type-1")).toHaveTextContent("Cláusula eliminada");
    expect(screen.getByTestId("change-page-1")).toHaveTextContent("Página 2");
    expect(screen.getByTestId("change-type-2")).toHaveTextContent("Cláusula modificada");
    expect(screen.getByTestId("change-page-2")).toHaveTextContent("Página 1 → 2");
    expect(within(screen.getByTestId("change-0")).getByText("No existía en la versión anterior")).toBeVisible();
    expect(within(screen.getByTestId("change-1")).getByText("Eliminada en esta versión")).toBeVisible();
  });

  it("separates a missing text from a clause that was added or deleted", async () => {
    detail([
      { change_type: "added", after: {} },
      { change_type: "removed", before: { full_text: "   " } },
      { change_type: "modified", before: { full_text: "Texto original" }, after: null },
      { change_type: "modified", before: null, after: null },
    ]);
    render(<ChangeDetailPage />);
    const texts = async (index: number) => Array.from((await screen.findByTestId(`change-${index}`)).querySelectorAll("pre"), (side) => side.textContent);
    expect(await texts(0)).toEqual(["No existía en la versión anterior", "Texto no disponible"]);
    expect(await texts(1)).toEqual(["Texto no disponible", "Eliminada en esta versión"]);
    expect(await texts(2)).toEqual(["Texto original", "Texto no disponible"]);
    expect(await texts(3)).toEqual(["Texto no disponible en la versión anterior", "Texto no disponible en esta versión"]);
  });

  it("lists how each alert changed once the new version was approved", async () => {
    detail([modified], "ready", {
      revision_status: {
        status: "available",
        trust_state: "trusted",
        is_current: true,
        current_basis: "trusted",
        materialization: {
          state: "materialized",
          qualifications: [],
          alert_reconciliation: {
            created: 1,
            changes: [
              { alert_id: "a1", title: "Retención del 10 %", outcome: "kept", reason: "Sigue presente en la versión 2" },
              { alert_id: "a2", title: "Penalidad por demora", outcome: "resolved", reason: "Resuelta por cambio de versión" },
              { alert_id: "a3", title: "Garantía", outcome: "reopened", reason: "El texto reapareció con cambios" },
            ],
          },
        },
      },
    });

    render(<ChangeDetailPage />);

    const card = within(await screen.findByTestId("alert-changes"));
    expect(card.getByTestId("alert-change-kept")).toHaveTextContent("Retención del 10 %");
    expect(card.getByTestId("alert-change-kept")).toHaveTextContent("Sigue presente en la versión 2");
    expect(card.getByTestId("alert-change-resolved")).toHaveTextContent("Resuelta por cambio de versión");
    expect(card.getByTestId("alert-change-reopened")).toHaveTextContent("Reabierta");
    expect(card.getByTestId("alert-changes-created")).toHaveTextContent("1 alerta nueva");
  });

  it("says the alerts update after approval while the new version is only proposed", async () => {
    detail([modified], "ready", {
      revision_status: { status: "available", trust_state: "proposed", is_current: false, materialization: null },
    });

    render(<ChangeDetailPage />);

    expect(await screen.findByTestId("alert-changes")).toHaveTextContent(/se actualizarán cuando apruebes/i);
  });

  it("shows nothing about alerts when the revision is not part of an approved history", async () => {
    detail([modified], "ready", { revision_status: { status: "available", trust_state: "rejected", is_current: false } });

    render(<ChangeDetailPage />);

    await screen.findByTestId("revision-status");
    expect(screen.queryByTestId("alert-changes")).not.toBeInTheDocument();
  });
});
