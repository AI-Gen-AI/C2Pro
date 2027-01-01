/**
 * Test Suite ID: TS-P0D-REPORT-UI-001
 * Current State Report view: honest states, evidence trust, scanability.
 */
import { describe, expect, it } from "vitest";
import { within } from "@testing-library/react";
import { renderWithProviders, screen } from "@/src/tests/test-utils";
import type { CurrentStateReport } from "@/lib/api/generated/models";
import { CurrentStateReportView } from "./CurrentStateReportView";
import { formatDate, formatDateTime } from "./current-state-format";
import { buildCurrentStateReport } from "./current-state-report.fixture";

function renderReport(report: CurrentStateReport = buildCurrentStateReport()) {
  renderWithProviders(<CurrentStateReportView report={report} />);
}

function section(key: string) {
  return screen.getByTestId(`section-${key}`);
}

describe("CurrentStateReportView", () => {
  it("leads with the attention items, most urgent first", () => {
    renderReport();
    const summary = screen.getByTestId("executive-summary");
    const items = within(summary).getAllByTestId("attention-item");
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent("Crítico");
    expect(items[0]).toHaveTextContent(
      "2 open critical or high-severity alert(s).",
    );
    expect(items[2]).toHaveTextContent(
      "4 review item(s) await a human decision.",
    );
  });

  it("says plainly when nothing needs attention, only when nothing was left unevaluated", () => {
    const report = buildCurrentStateReport();
    const summary = report.sections.executive_summary;
    renderReport({
      ...report,
      sections: {
        ...report.sections,
        executive_summary: {
          ...summary,
          data: summary.data
            ? {
                ...summary.data,
                attention_items: [],
                not_modeled_section_keys: [],
                unavailable_section_keys: [],
                error_section_keys: [],
                awaiting_analysis_document_count: 0,
              }
            : summary.data,
        },
        coherence: {
          ...report.sections.coherence,
          data: report.sections.coherence.data
            ? {
                ...report.sections.coherence.data,
                score: 87,
                missing_dimensions: [],
              }
            : report.sections.coherence.data,
        },
      },
    });
    expect(screen.getByTestId("executive-summary")).toHaveTextContent(
      "Con los datos disponibles, nada requiere atención.",
    );
  });

  it("never calls an empty attention list clean while parts of the project were not evaluated", () => {
    const report = buildCurrentStateReport();
    const summary = report.sections.executive_summary;
    renderReport({
      ...report,
      sections: {
        ...report.sections,
        executive_summary: {
          ...summary,
          data: summary.data
            ? {
                ...summary.data,
                attention_items: [],
                not_modeled_section_keys: ["coherence"],
              }
            : summary.data,
        },
      },
    });
    expect(screen.getByTestId("attention-not-evaluated")).toHaveTextContent(
      /NO es un resultado limpio/,
    );
    expect(screen.getByTestId("executive-summary")).not.toHaveTextContent(
      "Nada requiere atención",
    );
  });

  it("states which domains the report does not cover", () => {
    renderReport();
    const summary = screen.getByTestId("executive-summary");
    expect(summary).toHaveTextContent(
      "Aún no modelado: Riesgos, Obligaciones, Cronograma",
    );
    expect(summary).toHaveTextContent("No se pudo cargar: Desglose (WBS)");
  });

  it("explains a document count whose processing status is only partially known", () => {
    renderReport();
    expect(screen.getByTestId("executive-summary")).toHaveTextContent(
      "45 subidos (estado de los documentos cargado parcialmente)",
    );
  });

  it("shows report identity, generation time and what the fingerprint means", () => {
    renderReport();
    const header = screen.getByTestId("report-header");
    expect(header).toHaveTextContent("Hospital North");
    expect(header).toHaveTextContent(formatDate("2026-09-13T12:00:00Z"));
    expect(header).toHaveTextContent("a3f1c9d2e4b5");
    expect(header).toHaveTextContent("la misma huella significa el mismo estado");
  });

  it("gives every section a navigable heading", () => {
    renderReport();
    expect(
      screen.getByRole("heading", { level: 3, name: "Presupuesto" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 3, name: "Pendientes de decisión" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 3, name: "Calidad de la evidencia" }),
    ).toBeInTheDocument();
  });

  it("renders not-modeled domains with their reason and no data", () => {
    renderReport();
    for (const key of ["risks", "obligations", "schedule"]) {
      const card = section(key);
      expect(within(card).getByTestId("section-status")).toHaveTextContent(
        "Aún no modelado",
      );
      expect(
        within(card).getByTestId("section-reason"),
      ).not.toBeEmptyDOMElement();
    }
    expect(section("risks")).toHaveTextContent(
      "Risk-type findings are reported under Alerts",
    );
  });

  it("renders a failed source as could-not-load, not as empty", () => {
    renderReport();
    const card = section("wbs");
    expect(within(card).getByTestId("section-status")).toHaveTextContent(
      "No se pudo cargar",
    );
    expect(card).toHaveTextContent(
      "This source could not be read when the report was generated.",
    );
  });

  it("shows the six canonical Health categories honestly, never an unknown as zero", () => {
    renderReport();
    const card = section("health");
    const rows = within(card).getAllByTestId("health-category");
    expect(rows.map((row) => row.getAttribute("data-category"))).toEqual([
      "SCOPE",
      "BUDGET",
      "TIME",
      "TECHNICAL",
      "LEGAL",
      "QUALITY",
    ]);
    expect(card).toHaveTextContent("Desconocido / evidencia insuficiente");
    expect(card).not.toHaveTextContent("0%");
    expect(card).toHaveTextContent(
      "budget / bill of quantities (BoQ) not detected",
    );
    expect(card).toHaveTextContent(
      "Upload the budget or bill of quantities (BoQ) to assess BUDGET.",
    );
    expect(card).not.toHaveTextContent(/composite/i);
  });

  it("shows every section's evidence tier visibly", () => {
    renderReport();
    expect(
      within(section("documents")).getByTestId("evidence-tier"),
    ).toHaveTextContent("Registro del documento de origen");
    expect(
      within(section("stakeholders")).getByTestId("evidence-tier"),
    ).toHaveTextContent("Vínculo débil con la fuente");
    expect(
      within(section("budget")).getByTestId("evidence-tier"),
    ).toHaveTextContent("Sin vínculo con la fuente");
    expect(
      within(section("budget")).getByTestId("evidence-note"),
    ).toHaveTextContent(
      "Budget items record no source document or clause reference",
    );
  });

  it("says when a source records no timestamp instead of inventing one", () => {
    renderReport();
    expect(
      within(section("budget")).getByTestId("section-source"),
    ).toHaveTextContent("Los registros de origen no tienen fecha");
    expect(
      within(section("documents")).getByTestId("section-source"),
    ).toHaveTextContent(`A fecha de ${formatDateTime("2026-09-12T08:00:00Z")}`);
  });

  it("does not present unrecorded spend or remaining budget as fact", () => {
    renderReport();
    const card = section("budget");
    expect(card).toHaveTextContent("1250,50 €");
    expect(within(card).getByTestId("budget-spend")).toHaveTextContent(
      "Gasto no disponible / desconocido",
    );
    expect(within(card).getByTestId("budget-spend")).not.toHaveTextContent(
      "€0.00",
    );
    expect(within(card).getByTestId("budget-remaining")).toHaveTextContent(
      "No se muestra",
    );
    expect(card).toHaveTextContent("Currency is configured on the project");
  });

  it("marks partial counts instead of presenting them as complete", () => {
    renderReport();
    expect(
      within(section("documents")).getByTestId("partial-note"),
    ).toHaveTextContent(
      "Los recuentos cubren los documentos que se pudieron cargar, no los 45",
    );
    expect(
      within(section("stakeholders")).getByTestId("key-players"),
    ).toHaveTextContent("Desconocido");
    expect(
      within(section("hitl")).getByTestId("hitl-overdue"),
    ).toHaveTextContent("Desconocido");
  });

  it("flags overdue alerts and shows their evidence link strength", () => {
    renderReport();
    const card = section("alerts");
    const rows = within(card).getAllByTestId("alert-row");
    expect(rows[0]).toHaveTextContent("Penalty clause conflicts with schedule");
    expect(rows[0]).toHaveTextContent("Vencida");
    expect(rows[0]).toHaveTextContent("Vínculo sólido con la fuente");
    expect(rows[1]).not.toHaveTextContent("Vencida");
    expect(rows[1]).toHaveTextContent("Sin vínculo con la fuente");
  });

  it("surfaces RACI accountability gaps", () => {
    renderReport();
    expect(section("raci")).toHaveTextContent(
      "1 tarea(s) sin responsable final",
    );
  });

  it("summarizes evidence quality for every section", () => {
    renderReport();
    const table = screen.getByTestId("evidence-quality");
    expect(within(table).getAllByTestId("evidence-quality-row")).toHaveLength(
      13,
    );
    expect(table).toHaveTextContent("Partes interesadas");
    expect(within(table).getAllByRole("columnheader")).toHaveLength(4);
  });

  it("shows recorded spend from the explicit flag, not from whether remaining is present", () => {
    const report = buildCurrentStateReport();
    const budget = report.sections.budget;
    renderReport({
      ...report,
      sections: {
        ...report.sections,
        budget: {
          ...budget,
          data: budget.data
            ? {
                ...budget.data,
                spent_amount: "400",
                spend_recorded: true,
                remaining_budget: null,
              }
            : budget.data,
        },
      },
    });
    const spend = within(section("budget")).getByTestId("budget-spend");
    expect(spend).toHaveTextContent("400,00 €");
    expect(spend).not.toHaveTextContent("Gasto no disponible / desconocido");
    expect(
      within(section("budget")).getByTestId("budget-remaining"),
    ).toHaveTextContent("No se muestra");
  });

  it("cites the health snapshot the section was projected from", () => {
    renderReport();
    expect(
      within(section("health")).getByTestId("section-source"),
    ).toHaveTextContent("instantánea 7e1d2c3b");
  });

  it("shows which revision is trusted and which one still awaits approval, with hashes", () => {
    renderReport();
    const documents = within(section("documents"));
    expect(documents.getByTestId("document-trusted-revision")).toHaveAttribute(
      "data-blob-hash",
      "a".repeat(64),
    );
    expect(
      documents.getByTestId("document-trusted-revision"),
    ).toHaveTextContent("Versión de confianza 1");
    expect(documents.getByTestId("document-pending-revision")).toHaveAttribute(
      "data-blob-hash",
      "b".repeat(64),
    );
    expect(
      documents.getByTestId("document-pending-revision"),
    ).toHaveTextContent("pendiente de aprobación");
  });

  it("labels documents by lifecycle, keeping analyzed, awaiting analysis and parsed apart", () => {
    const report = buildCurrentStateReport();
    const documents = report.sections.documents;
    renderReport({
      ...report,
      sections: {
        ...report.sections,
        documents: {
          ...documents,
          data: documents.data
            ? {
                ...documents.data,
                by_lifecycle_status: {
                  analyzed: 12,
                  analysis_pending: 5,
                  parsed: 3,
                  uploaded: 3,
                  processing: 1,
                  error: 2,
                },
              }
            : documents.data,
        },
      },
    });
    const card = section("documents");
    expect(card).toHaveTextContent("Contrato · Analizado");
    expect(card).toHaveTextContent("Analizado: 12");
    expect(card).toHaveTextContent("Análisis pendiente: 5");
    expect(card).toHaveTextContent("Leído: 3");
    expect(card).toHaveTextContent("Subido: 3");
    expect(card).toHaveTextContent("En proceso: 1");
    expect(card).toHaveTextContent("Error: 2");
    expect(card).not.toHaveTextContent("Processed");
    expect(card).not.toHaveTextContent("Queued");
  });

  it("states how many documents are analyzed and how many await analysis", () => {
    const report = buildCurrentStateReport();
    const summary = report.sections.executive_summary;
    renderReport({
      ...report,
      sections: {
        ...report.sections,
        executive_summary: {
          ...summary,
          data: summary.data
            ? {
                ...summary.data,
                document_count: 20,
                analyzed_document_count: 12,
                awaiting_analysis_document_count: 8,
              }
            : summary.data,
        },
      },
    });
    const card = screen.getByTestId("executive-summary");
    expect(card).toHaveTextContent(
      "20 subidos · 12 analizados · 8 pendientes de análisis",
    );
    expect(card).not.toHaveTextContent("processed");
  });

  it("describes the WBS tab's items with coverage and per-item evidence strength", () => {
    const report = buildCurrentStateReport();
    renderReport({
      ...report,
      sections: {
        ...report.sections,
        wbs: {
          status: "available",
          status_reason: null,
          source_domain: "wbs",
          source_as_of: null,
          evidence_tier: "unlinked",
          evidence_note:
            "Some WBS items record no source document or clause. WBS items record no timestamps.",
          data: {
            authority_state: "LEGACY_UNGOVERNED",
            approved: false,
            scope_label: "Unapproved / Legacy WBS",
            baseline_no: null,
            approved_scope_item_count: 0,
            unapproved_item_count: 3,
            dates_schedule_authority: false,
            budget_cost_authority: false,
            item_count: 3,
            root_count: 1,
            leaf_count: 2,
            max_level: 2,
            by_item_type: { deliverable: 1, work_package: 2 },
            items_with_budget: 1,
            items_with_planned_dates: 0,
            roots: [
              {
                id: "e5e5e5e5-0000-4000-8000-000000000001",
                code: "1",
                name: "Harbour Extension",
                level: 1,
                item_type: "deliverable",
                planned_start: null,
                planned_end: null,
                budget_allocated: null,
                evidence_tier: "strong_linked",
              },
            ],
            truncated: false,
            evidence_breakdown: {
              strong_linked: 1,
              weak_linked: 0,
              unlinked: 2,
            },
          },
        },
      },
    });
    const card = section("wbs");
    // PC-2a.3: a legacy WBS is shown, explicitly unapproved
    expect(within(card).getByTestId("wbs-scope")).toHaveTextContent(
      "Unapproved / Legacy WBS · alcance del proyecto sin aprobar",
    );
    expect(card).toHaveTextContent(
      "3 elemento(s) · 1 de primer nivel · 2 finales · nivel máximo 2",
    );
    expect(within(card).getByTestId("wbs-coverage")).toHaveTextContent(
      "1 de 3 con presupuesto · 0 de 3 con fecha de inicio y fin previstas",
    );
    expect(card).toHaveTextContent("Harbour Extension");
    expect(card).toHaveTextContent("Deliverable · Vínculo sólido con la fuente");
    expect(within(card).getByTestId("section-source")).toHaveTextContent(
      "Los registros de origen no tienen fecha",
    );
  });

  it.each([false, true])(
    "shows every evidence link, including relative deadlines (%s)",
    (relative) => {
      const report = buildCurrentStateReport();
      const documentId = "11111111-1111-4111-8111-111111111111";
      const rowId = "22222222-2222-4222-8222-222222222222";
      const revQuote = "33333333-3333-4333-8333-333333333333";
      const revRow = "44444444-4444-4444-8444-444444444444";
      const withEvidence = {
        ...report,
        sections: {
          ...report.sections,
          source_discrepancies: {
            status: "available",
            status_reason: null,
            source_domain: "project_graph",
            source_as_of: "2026-11-04T21:30:00Z",
            source_ref: "event-1",
            evidence_tier: "weak_linked",
            evidence_note: "Provisional, not scored.",
            data: {
              items: [
                {
                  rule_id: "DET-CRS-SCHDEAD",
                  summary: "Schedule ends after contractual date by 92 days",
                  state: "PROVISIONAL",
                  scored: false,
                  requires_human_review: true,
                  compared_values: {
                    overrun_days: 92,
                    planned_finish: "2027-09-30",
                    ...(relative
                      ? { deadline_basis: "RELATIVE_TO_COMMENCEMENT" }
                      : {}),
                  },
                  sources: [
                    {
                      role: "verified_document_quote",
                      document_id: documentId,
                      revision_id: revQuote,
                      source_locator: "verified-quote:abcdef123",
                      source_quote:
                        "The contractual completion date is 2027-06-30.",
                      source_quote_sha256: "a".repeat(64),
                    },
                    ...(relative
                      ? [
                          {
                            role: "verified_document_quote",
                            document_id: documentId,
                            revision_id: revQuote,
                            source_locator: "chunk:second:0-66",
                            source_quote:
                              "Commencement and duration are separate contractual premises.",
                            source_quote_sha256: "d".repeat(64),
                          },
                        ]
                      : []),
                    {
                      role: "original_source_row",
                      family: "schedule",
                      document_id: rowId,
                      revision_id: revRow,
                      source_locator: "Schedule!4",
                      blob_sha256: "b".repeat(64),
                      unit_sha256: "c".repeat(64),
                    },
                  ],
                },
              ],
            },
          },
        },
      } as unknown as CurrentStateReport;
      renderReport(withEvidence);
      const card = section("source_discrepancies");
      expect(within(card).getByTestId("section-status")).toHaveTextContent(
        "Disponible",
      );
      expect(card).toHaveTextContent("Provisional");
      expect(card).toHaveTextContent("ni líneas base aprobadas de presupuesto o cronograma");
      expect(card).toHaveTextContent("92 days");
      expect(card).toHaveTextContent(
        `localizador verified-quote:abcdef123 · huella ${"a".repeat(64)}`,
      );
      expect(
        within(card).getAllByTestId("source-discrepancy-item"),
      ).toHaveLength(1);
      const links = within(card).getAllByTestId(
        "source-discrepancy-evidence-link",
      );
      expect(links).toHaveLength(relative ? 3 : 2);
      expect(
        within(card).queryByTestId("source-discrepancy-unverified-source"),
      ).not.toBeInTheDocument();
      if (relative)
        expect(card).toHaveTextContent(
          "Commencement and duration are separate contractual premises.",
        );
      expect(links[0].getAttribute("href")).toBe(
        `/projects/${report.project.id}/evidence?documentId=${documentId}&revisionId=${revQuote}`,
      );
      expect(links[links.length - 1].getAttribute("href")).toBe(
        `/projects/${report.project.id}/evidence?documentId=${rowId}&revisionId=${revRow}&locator=Schedule!4&expectedHash=${"b".repeat(64)}`,
      );
      expect(card).toHaveTextContent("No se garantiza que la cita aparezca resaltada");
    },
  );

  it("does not invent a second evidence link when a compared source is incomplete", () => {
    const report = buildCurrentStateReport();
    const withMissingSource = {
      ...report,
      sections: {
        ...report.sections,
        source_discrepancies: {
          status: "available",
          status_reason: null,
          source_domain: "project_graph",
          source_as_of: "2026-11-04T21:30:00Z",
          source_ref: "event-1",
          evidence_tier: "weak_linked",
          evidence_note: "Provisional, not scored.",
          data: {
            items: [
              {
                rule_id: "DET-CRS-BUDGET",
                summary: "A value differs between two sources",
                state: "PROVISIONAL",
                scored: false,
                requires_human_review: true,
                compared_values: { delta: "reported by source data" },
                sources: [
                  {
                    role: "verified_document_quote",
                    document_id: "document-a",
                    revision_id: "revision-a",
                    source_locator: "clause 3",
                    source_quote_sha256: "a".repeat(64),
                  },
                  {
                    role: "original_source_row",
                    document_id: "document-b",
                    revision_id: null,
                    source_locator: "Budget!5",
                    blob_sha256: "b".repeat(64),
                  },
                ],
              },
            ],
          },
        },
      },
    } as unknown as CurrentStateReport;

    renderReport(withMissingSource);
    const card = section("source_discrepancies");
    expect(
      within(card).getAllByTestId("source-discrepancy-evidence-link"),
    ).toHaveLength(1);
    expect(
      within(card).getByTestId("source-discrepancy-unverified-source"),
    ).toHaveTextContent(
      "Fuente sin verificar: esta comparación aún no tiene dos fuentes vinculadas a una versión, un localizador y una huella.",
    );
    expect(card).toHaveTextContent(
      "Siguiente paso: localizar y verificar la fuente que falta",
    );
    expect(card).not.toHaveTextContent("revision null");
  });

  it("keeps a null coherence score as NOT EVALUATED rather than normalizing it to zero", () => {
    const report = buildCurrentStateReport();
    const summary = report.sections.executive_summary;
    renderReport({
      ...report,
      sections: {
        ...report.sections,
        executive_summary: {
          ...summary,
          data: summary.data
            ? {
                ...summary.data,
                attention_items: [],
                not_modeled_section_keys: [],
                unavailable_section_keys: [],
                error_section_keys: [],
                awaiting_analysis_document_count: 0,
              }
            : summary.data,
        },
      },
    });
    const card = section("coherence");
    expect(card).toHaveTextContent("Índice: SIN EVALUAR");
    expect(card).not.toHaveTextContent("Índice: 0");
    expect(card).not.toHaveTextContent("0%");
    expect(screen.getByTestId("attention-not-evaluated")).toHaveTextContent(
      "una coherencia incompleta",
    );
  });

  it("does not invent discrepancy findings when an older backend omits the section", () => {
    renderReport();
    expect(
      screen.queryByTestId("section-source_discrepancies"),
    ).not.toBeInTheDocument();
  });

  it("does not invent decision proposals when an older backend omits the section", () => {
    const report = buildCurrentStateReport();
    expect(report.sections.decision_proposals).toBeUndefined();
    renderReport(report);
    expect(
      screen.queryByTestId("section-decision_proposals"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByTestId("current-state-decision-proposals"),
    ).not.toBeInTheDocument();
  });

  it("renders a decision proposal whose optional status is absent without inventing one", () => {
    const report = buildCurrentStateReport();
    const sourceDocumentId = "55555555-5555-4555-8555-555555555555";
    const sourceRevisionId = "66666666-6666-4666-8666-666666666666";
    const withDecision: CurrentStateReport = {
      ...report,
      sections: {
        ...report.sections,
        decision_proposals: {
          status: "available",
          status_reason: null,
          source_domain: "analysis",
          source_as_of: null,
          evidence_tier: "weak_linked",
          evidence_note: null,
          data: {
            items: [
              {
                analysis_id: "77777777-7777-4777-8777-777777777777",
                document_id: sourceDocumentId,
                revision_id: sourceRevisionId,
                source_document_id: sourceDocumentId,
                source_revision_id: sourceRevisionId,
                title: "Clarify liquidated damages cap",
                proposed_action: "Request a capped LD clause",
                priority_proposal: "high",
              },
            ],
          },
        },
      },
    };
    renderReport(withDecision);
    const card = section("decision_proposals");
    const list = within(card).getByTestId("current-state-decision-proposals");
    expect(list).toHaveTextContent("Clarify liquidated damages cap · high");
    expect(list).toHaveTextContent("Request a capped LD clause");
    expect(list).toHaveTextContent(
      "Origen verificado",
    );
    expect(list).not.toHaveTextContent("PROPOSED_REQUIRES_HUMAN_REVIEW");
    expect(list).not.toHaveTextContent("undefined");
  });

  it("renders an empty section with its reason", () => {
    const report = buildCurrentStateReport();
    const emptyAlerts: CurrentStateReport = {
      ...report,
      sections: {
        ...report.sections,
        alerts: {
          status: "empty",
          status_reason: "No alerts have been raised for this project.",
          source_domain: "alerts",
          source_as_of: null,
          evidence_tier: "unavailable",
          evidence_note: null,
          data: null,
        },
      },
    };
    renderReport(emptyAlerts);
    const card = section("alerts");
    expect(within(card).getByTestId("section-status")).toHaveTextContent(
      "Sin registros",
    );
    expect(card).toHaveTextContent(
      "No alerts have been raised for this project.",
    );
    expect(within(card).getByTestId("evidence-tier")).toHaveTextContent(
      "Sin datos para evaluar",
    );
  });
});
