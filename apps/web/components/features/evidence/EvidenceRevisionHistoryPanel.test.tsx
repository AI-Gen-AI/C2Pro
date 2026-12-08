import { beforeEach, describe, expect, it, vi } from "vitest";
import { englishFindings } from "@/src/tests/english-sweep";
import { fireEvent, render, screen } from "@testing-library/react";
import { EvidenceRevisionHistoryPanel } from "./EvidenceRevisionHistoryPanel";

const listRevisions = vi.fn();
const readRevisionClauses = vi.fn();

vi.mock("@/lib/api/generated/documents/documents", () => ({
  useListDocumentRevisionStatusesEndpointApiV1DocumentsDocumentIdRevisionsGet:
    (...args: unknown[]) => listRevisions(...args),
  useGetDocumentEntitiesEndpointApiV1DocumentsDocumentIdEntitiesGet:
    (...args: unknown[]) => readRevisionClauses(...args),
}));

describe("EvidenceRevisionHistoryPanel — read-only revision truth", () => {
  beforeEach(() => {
    listRevisions.mockReset();
    readRevisionClauses.mockReset();
    listRevisions.mockReturnValue({
      data: [
        {
          revision_id: "revision-A",
          rev_no: 1,
          status: "available",
          trust_state: "trusted",
          is_current: false,
          current_basis: "unresolved",
        },
        {
          revision_id: "revision-B",
          rev_no: 2,
          status: "available",
          trust_state: "proposed",
          is_current: false,
          current_basis: "unresolved",
        },
      ],
      isLoading: false,
      isError: false,
    });
    readRevisionClauses.mockImplementation(
      (_documentId: string, params: { revision_id: string | null }) => {
        const isRevisionA = params.revision_id === "revision-A";
        const prefix = isRevisionA ? "A" : "B";
        return {
          data: Array.from({ length: isRevisionA ? 9 : 7 }, (_, index) => ({
            id: `${prefix}-clause-${index + 1}`,
            type: "clause",
            text: `${prefix} Clause ${index + 1}: obligation`,
          })),
          isLoading: false,
          isError: false,
        };
      },
    );
  });

  it("shows proposed/historical separately and previews exactly selected revision without changing trust", () => {
    render(<EvidenceRevisionHistoryPanel documentId="doc-1" />);

    expect(screen.getByText(/No hay una versión vigente de confianza/i)).toBeInTheDocument();
    expect(screen.getByText(/Propuesta — sin confianza/i)).toBeInTheDocument();
    expect(screen.queryByText(/No clauses extracted/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Versión 2/i }));

    expect(readRevisionClauses).toHaveBeenCalledWith(
      "doc-1",
      { revision_id: "revision-B" },
      { query: { enabled: true } },
    );
    expect(screen.getByText(/7 cláusulas guardadas en la versión seleccionada/i)).toBeInTheDocument();
    expect(screen.getByText("B Clause 1: obligation")).toBeInTheDocument();
    expect(screen.getByText(/Vista de solo lectura de versiones históricas o propuestas/i)).toBeInTheDocument();
  });

  it("switches A=9 and B=7 without displaying clauses from a different revision", () => {
    render(<EvidenceRevisionHistoryPanel documentId="doc-1" />);

    fireEvent.click(screen.getByRole("button", { name: /Versión 1/i }));
    expect(screen.getByText(/9 cláusulas guardadas en la versión seleccionada/i)).toBeInTheDocument();
    expect(screen.getByText("A Clause 9: obligation")).toBeInTheDocument();
    expect(screen.queryByText("B Clause 7: obligation")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Versión 2/i }));
    expect(screen.getByText(/7 cláusulas guardadas en la versión seleccionada/i)).toBeInTheDocument();
    expect(screen.getByText("B Clause 7: obligation")).toBeInTheDocument();
    expect(screen.queryByText("A Clause 9: obligation")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Versión 1/i }));
    expect(screen.getByText(/9 cláusulas guardadas en la versión seleccionada/i)).toBeInTheDocument();
    expect(screen.getByText("A Clause 9: obligation")).toBeInTheDocument();
    expect(screen.queryByText("B Clause 7: obligation")).not.toBeInTheDocument();
  });

  it("S6 — compares authoritative A against proposed B as separate read-only clause sources", () => {
    listRevisions.mockReturnValue({
      data: [
        {
          revision_id: "revision-A",
          rev_no: 1,
          status: "available",
          trust_state: "trusted",
          is_current: true,
          current_basis: "trusted",
        },
        {
          revision_id: "revision-B",
          rev_no: 2,
          status: "available",
          trust_state: "proposed",
          is_current: false,
          current_basis: "trusted",
        },
      ],
      isLoading: false,
      isError: false,
    });
    render(<EvidenceRevisionHistoryPanel documentId="doc-1" projectId="proj-123" />);
    expect(screen.getByRole("button", { name: /Versión 1 — Versión vigente de confianza/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Versión 2/i }));

    const warning = screen.getByTestId("revision-proposal-warning");
    expect(warning).toHaveTextContent(/es una propuesta y no está autorizada/i);
    expect(warning).toHaveTextContent(/versión aprobada 1 sigue siendo la vigente de confianza/i);
    const compare = screen.getByTestId("revision-a-b-comparison");
    expect(compare).toHaveTextContent(/Etiquetas de cláusulas extraídas, solo lectura; no son una verificación del texto original ni una comparación de cambios calculada/i);

    const baseline = screen.getByTestId("revision-approved-baseline");
    expect(baseline).toHaveTextContent("9 cláusulas extraídas guardadas");
    // A and B show only the first three revision-scoped extracted clause rows, not inferred matches.
    expect(baseline).toHaveTextContent("A Clause 1: obligation");
    const proposed = screen.getByTestId("revision-proposed-source");
    expect(proposed).toHaveTextContent("7 cláusulas extraídas guardadas");
    expect(proposed).toHaveTextContent("B Clause 1: obligation");
    expect(baseline).not.toHaveTextContent("B Clause 1: obligation");
    expect(proposed).not.toHaveTextContent("A Clause 1: obligation");
    expect(readRevisionClauses).toHaveBeenCalledWith(
      "doc-1",
      { revision_id: "revision-A" },
      { query: { enabled: true } },
    );
    expect(readRevisionClauses).toHaveBeenCalledWith(
      "doc-1",
      { revision_id: "revision-B" },
      { query: { enabled: true } },
    );
    expect(screen.getByRole("link", { name: /Ver las comparaciones registradas en Qué ha cambiado/i }))
      .toHaveAttribute("href", "/projects/proj-123/changes");

    fireEvent.click(screen.getByRole("button", { name: /Versión 1/i }));
    expect(screen.queryByTestId("revision-a-b-comparison")).not.toBeInTheDocument();
    expect(screen.queryByTestId("revision-proposal-warning")).not.toBeInTheDocument();
  });

  it("S6 — never assumes a trusted A from an unresolved or lone revision when B is proposed", () => {
    listRevisions.mockReturnValue({
      data: [
        {
          revision_id: "revision-A",
          rev_no: 1,
          status: "available",
          trust_state: "trusted",
          is_current: true,
          current_basis: "single_revision",
        },
        {
          revision_id: "revision-B",
          rev_no: 2,
          status: "available",
          trust_state: "proposed",
          is_current: false,
          current_basis: "unresolved",
        },
      ],
      isLoading: false,
      isError: false,
    });
    render(<EvidenceRevisionHistoryPanel documentId="doc-1" projectId="proj-123" />);
    fireEvent.click(screen.getByRole("button", { name: /Versión 2/i }));
    expect(screen.getByTestId("revision-proposal-warning")).toHaveTextContent(
      /No se puede verificar ninguna versión vigente de confianza/i,
    );
    expect(screen.queryByTestId("revision-a-b-comparison")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Versión vigente de confianza/i })).not.toBeInTheDocument();
  });

  it("S6 — after a verified approval B becomes trusted current and A becomes history", () => {
    listRevisions.mockReturnValue({
      data: [
        {
          revision_id: "revision-A",
          rev_no: 1,
          status: "available",
          trust_state: "trusted",
          is_current: false,
          current_basis: "trusted",
        },
        {
          revision_id: "revision-B",
          rev_no: 2,
          status: "available",
          trust_state: "trusted",
          is_current: true,
          current_basis: "trusted",
        },
      ],
      isLoading: false,
      isError: false,
    });
    render(<EvidenceRevisionHistoryPanel documentId="doc-1" projectId="proj-123" />);
    expect(screen.getByRole("button", { name: /Versión 2 — Versión vigente de confianza/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Versión 1 — Versión de confianza — no vigente/i }))
      .toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Versión 2/i }));
    expect(screen.queryByTestId("revision-a-b-comparison")).not.toBeInTheDocument();
    expect(screen.queryByTestId("revision-proposal-warning")).not.toBeInTheDocument();
    expect(screen.getByText(/7 cláusulas guardadas en la versión seleccionada/i)).toBeInTheDocument();
  });

  it("S6 — a rejected B remains historical and cannot displace approved A", () => {
    listRevisions.mockReturnValue({
      data: [
        {
          revision_id: "revision-A",
          rev_no: 1,
          status: "available",
          trust_state: "trusted",
          is_current: true,
          current_basis: "trusted",
        },
        {
          revision_id: "revision-B",
          rev_no: 2,
          status: "available",
          trust_state: "rejected",
          is_current: false,
          current_basis: "trusted",
        },
      ],
      isLoading: false,
      isError: false,
    });
    render(<EvidenceRevisionHistoryPanel documentId="doc-1" projectId="proj-123" />);
    expect(screen.getByRole("button", { name: /Versión 1 — Versión vigente de confianza/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Versión 2 — Rechazada — histórica/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Versión 2/i }));
    expect(screen.getByText(/7 cláusulas guardadas en la versión seleccionada/i)).toBeInTheDocument();
    expect(screen.queryByTestId("revision-a-b-comparison")).not.toBeInTheDocument();
    expect(screen.queryByTestId("revision-proposal-warning")).not.toBeInTheDocument();
  });

  it("never labels a revision trusted-current when its current authority is unresolved", () => {
    listRevisions.mockReturnValue({
      data: [
        {
          revision_id: "revision-A",
          rev_no: 1,
          status: "available",
          trust_state: "trusted",
          is_current: true,
          current_basis: "unresolved",
        },
        {
          revision_id: "revision-B",
          rev_no: 2,
          status: "available",
          trust_state: "proposed",
          is_current: false,
          current_basis: "unresolved",
        },
      ],
      isLoading: false,
      isError: false,
    });

    render(<EvidenceRevisionHistoryPanel documentId="doc-1" />);
    expect(screen.getByText(/No hay una versión vigente de confianza/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Versión vigente de confianza/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /vigencia sin resolver/i })).toBeInTheDocument();
  });

  it("never reports zero extraction when no trusted-current projection is resolvable", () => {
    listRevisions.mockReturnValue({
      data: [],
      isLoading: false,
      isError: false,
    });

    render(<EvidenceRevisionHistoryPanel documentId="doc-1" />);
    expect(screen.getByText(/Este documento no tiene historial de versiones/i)).toBeInTheDocument();
    expect(screen.queryByText(/0 clauses extracted/i)).not.toBeInTheDocument();
  });

  it("shows a load failure instead of an empty-evidence claim", () => {
    listRevisions.mockReturnValue({ data: undefined, isLoading: false, isError: true });
    render(<EvidenceRevisionHistoryPanel documentId="doc-1" />);
    expect(screen.getByText(/No se pudo cargar el historial de versiones/i)).toBeInTheDocument();
  });

  it("has no English text in the history, the preview, the empty state or the error state", () => {
    const loaded = render(<EvidenceRevisionHistoryPanel documentId="doc-1" />);
    fireEvent.click(screen.getByRole("button", { name: /^Versión 1 —/ }));
    expect(englishFindings(loaded.container)).toEqual([]);
    loaded.unmount();
    listRevisions.mockReturnValue({ data: [], isLoading: false, isError: false });
    const empty = render(<EvidenceRevisionHistoryPanel documentId="doc-1" />);
    expect(englishFindings(empty.container)).toEqual([]);
    empty.unmount();
    listRevisions.mockReturnValue({ data: undefined, isLoading: false, isError: true });
    const failed = render(<EvidenceRevisionHistoryPanel documentId="doc-1" />);
    expect(englishFindings(failed.container)).toEqual([]);
  });
});
