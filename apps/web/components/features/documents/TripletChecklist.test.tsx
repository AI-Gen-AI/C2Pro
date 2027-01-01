import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@/src/tests/test-utils";
import {
  deriveTripletChecklist,
  failedSourcesNotice,
  TripletChecklist,
} from "@/components/features/documents/TripletChecklist";
import type { DocumentInfo } from "@/types/document";

function doc(
  type: DocumentInfo["type"],
  status: DocumentInfo["status"],
  lifecycleStatus?: DocumentInfo["lifecycleStatus"],
): DocumentInfo {
  return {
    id: `${type}-${status}`,
    name: `${type}.${type === "budget" ? "xlsx" : "pdf"}`,
    type,
    extension: type === "budget" ? "xlsx" : "pdf",
    url: "",
    status,
    lifecycleStatus,
  };
}

describe("TripletChecklist", () => {
  it("derives missing, processing, and ready states for the required triplet", () => {
    const result = deriveTripletChecklist([
      doc("contract", "parsed"),
      doc("budget", "processing"),
      doc("other", "parsed"),
    ]);

    expect(result.slots).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ type: "contract", state: "ready" }),
        expect.objectContaining({ type: "budget", state: "processing" }),
        expect.objectContaining({ type: "schedule", state: "missing" }),
      ]),
    );
    expect(result.complete).toBe(false);
  });

  it("tells a document awaiting a human decision apart from one still processing and from a missing one", () => {
    const result = deriveTripletChecklist([
      doc("contract", "processing", "review_required"),
      doc("budget", "processing"),
    ]);

    expect(result.slots).toEqual([
      expect.objectContaining({ type: "contract", state: "awaiting_approval" }),
      expect.objectContaining({ type: "budget", state: "processing" }),
      expect.objectContaining({ type: "schedule", state: "missing" }),
    ]);
    expect(result.complete).toBe(false);
  });

  it("a ready document wins over another revision of the same type that awaits approval", () => {
    const result = deriveTripletChecklist([
      doc("contract", "processing", "review_required"),
      { ...doc("contract", "parsed", "analyzed"), id: "contract-older" },
    ]);

    expect(result.slots[0]).toEqual(expect.objectContaining({ type: "contract", state: "ready" }));
  });

  it("says in plain words that the contract awaits approval and that nothing is evaluated", () => {
    render(<TripletChecklist documents={[doc("contract", "processing", "review_required")]} />);

    expect(screen.getByText("Pendiente de aprobación")).toBeInTheDocument();
    const notice = screen.getByTestId("triplet-awaiting-approval");
    expect(notice).toHaveTextContent(/el contrato está pendiente de aprobación/i);
    expect(notice).toHaveTextContent(/no se genera ningún índice/i);
    expect(screen.queryByText(/not found/i)).not.toBeInTheDocument();
  });

  it("shows no awaiting-approval notice for a project without documents", () => {
    render(<TripletChecklist documents={[]} />);

    expect(screen.queryByTestId("triplet-awaiting-approval")).not.toBeInTheDocument();
    expect(screen.queryByText("Pendiente de aprobación")).not.toBeInTheDocument();
    expect(screen.getAllByText("No subido")).toHaveLength(3);
  });

  it("explains the awaiting-approval state in the compact checklist too", () => {
    render(<TripletChecklist documents={[doc("contract", "processing", "review_required")]} compact />);

    expect(screen.getByText(/el contrato está pendiente de aprobación/i)).toBeInTheDocument();
    expect(screen.getByTestId("triplet-awaiting-approval")).toBeInTheDocument();
  });

  it("renders per-slot upload CTAs for missing documents", () => {
    const onUploadType = vi.fn();

    render(
      <TripletChecklist
        documents={[doc("contract", "parsed")]}
        onUploadType={onUploadType}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /subir presupuesto/i }));

    expect(screen.getByText("Contrato")).toBeInTheDocument();
    expect(screen.getByText("Listo")).toBeInTheDocument();
    expect(screen.getByText("Cronograma")).toBeInTheDocument();
    expect(screen.getAllByText("No subido")).toHaveLength(2);
    expect(onUploadType).toHaveBeenCalledWith("budget");
  });

  it("collapses into the success row when the triplet is complete", () => {
    render(
      <TripletChecklist
        documents={[
          doc("contract", "parsed"),
          doc("budget", "analyzed" as DocumentInfo["status"]),
          doc("schedule", "parsed"),
        ]}
        coherenceHref="/projects/proj-1/coherence"
      />,
    );

    expect(
      screen.getByText(/documentos disponibles para evaluar la coherencia/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /abrir coherencia/i })).toHaveAttribute(
      "href",
      "/projects/proj-1/coherence",
    );
    expect(screen.queryByText("No subido")).not.toBeInTheDocument();
  });
});

describe("B1 selective run (contract analysed, not pending)", () => {
  it("maps a contract awaiting approval to 'analyzed' only for a selective run", () => {
    const docs = [doc("contract", "processing", "review_required")];
    expect(deriveTripletChecklist(docs).slots[0].state).toBe("awaiting_approval");
    const selective = deriveTripletChecklist(docs, { selective: true });
    expect(selective.slots[0].state).toBe("analyzed");
    expect(selective.complete).toBe(false);
  });

  it("is complete with an analysed contract plus budget and schedule, and shows no approval notice", () => {
    const docs = [
      doc("contract", "processing", "review_required"),
      doc("budget", "parsed"),
      doc("schedule", "parsed"),
    ];
    expect(deriveTripletChecklist(docs, { selective: true }).complete).toBe(true);
    render(<TripletChecklist documents={docs.slice(0, 1)} selective compact />);
    expect(screen.getByText(/contrato: análisis completado/i)).toBeInTheDocument();
    expect(screen.queryByTestId("triplet-awaiting-approval")).not.toBeInTheDocument();
  });
});

describe("a source whose document failed is not 'en proceso'", () => {
  it("derives an explicit error state for a budget whose processing failed", () => {
    const result = deriveTripletChecklist([doc("contract", "parsed"), doc("budget", "error")]);

    expect(result.slots).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ type: "budget", state: "error" }),
      ]),
    );
    expect(result.complete).toBe(false);
  });

  it("keeps the error state after Retry fails again (processing status, exhausted retry lifecycle)", () => {
    // The retry re-enqueues the same file, it fails again, and the durable lifecycle says so
    // while the legacy polling status may still read "processing".
    const retried = doc("budget", "processing", "failed_retryable");

    expect(deriveTripletChecklist([retried]).slots[1].state).toBe("error");
    expect(deriveTripletChecklist([retried]).slots[1].state).not.toBe("processing");
  });

  it("shows Error and the failed-source notice, never 'En proceso'", () => {
    render(<TripletChecklist documents={[doc("contract", "parsed"), doc("budget", "error")]} />);

    expect(screen.getByText("Error")).toBeInTheDocument();
    const notice = screen.getByTestId("triplet-failed");
    expect(notice).toHaveTextContent(/el presupuesto no se pudo analizar/i);
    expect(notice).toHaveTextContent(/no cuenta como analizada/i);
    expect(screen.queryByText("En proceso")).not.toBeInTheDocument();
  });

  it("a ready revision of the same type still wins over a failed one", () => {
    const result = deriveTripletChecklist([
      doc("budget", "error"),
      { ...doc("budget", "parsed", "analyzed"), id: "budget-newer" },
    ]);

    expect(result.slots[1].state).toBe("ready");
    expect(failedSourcesNotice(result)).toBeNull();
  });
});
