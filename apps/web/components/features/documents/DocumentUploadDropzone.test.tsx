/**
 * Test Suite ID: S2-09
 * Roadmap Reference: S2-09 Document upload (drag-drop, PDF/XLSX/BC3, chunked)
 */
import { fireEvent, render, screen, waitFor } from "@/src/tests/test-utils";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DocumentUploadDropzone } from "@/components/features/documents/DocumentUploadDropzone";

const uploadDocumentMock = vi.fn();
const getTokenMock = vi.fn();

vi.mock("@/lib/api", () => ({
  uploadDocument: (...args: unknown[]) => uploadDocumentMock(...args),
}));

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({
    getToken: getTokenMock,
  }),
}));

function createFile(name: string, type: string, size = 1024): File {
  return new File([new Uint8Array(size)], name, { type });
}

describe("S2-09 - DocumentUploadDropzone", () => {
  afterEach(() => {
    uploadDocumentMock.mockReset();
    getTokenMock.mockReset();
  });

  it("rejects non-allowlisted extensions with explicit error", async () => {
    render(<DocumentUploadDropzone projectId="proj_demo_001" />);

    const dropzone = screen.getByRole("button", { name: /subir documentos/i });
    fireEvent.drop(dropzone, {
      dataTransfer: {
        files: [createFile("malware.exe", "application/x-msdownload")],
      },
    });

    expect(
      await screen.findByText(
        /tipo de archivo no admitido: \.exe\. se admiten: pdf, docx, xlsx, bc3/i,
      ),
    ).toBeInTheDocument();
    expect(uploadDocumentMock).not.toHaveBeenCalled();
  });

  it("stages dropped files with extension-based document type defaults", async () => {
    render(<DocumentUploadDropzone projectId="proj_demo_001" />);

    const dropzone = screen.getByRole("button", { name: /subir documentos/i });
    fireEvent.drop(dropzone, {
      dataTransfer: {
        files: [
          createFile("contract.pdf", "application/pdf"),
          createFile("budget.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
          createFile("schedule.bc3", "application/octet-stream"),
        ],
      },
    });

    expect(await screen.findByText("contract.pdf")).toBeInTheDocument();
    expect(screen.getByText("budget.xlsx")).toBeInTheDocument();
    expect(screen.getByText("schedule.bc3")).toBeInTheDocument();
    expect(screen.getByLabelText(/tipo de documento de contract\.pdf/i)).toHaveTextContent("Contrato");
    expect(screen.getByLabelText(/tipo de documento de budget\.xlsx/i)).toHaveTextContent("Presupuesto");
    expect(screen.getByLabelText(/tipo de documento de schedule\.bc3/i)).toHaveTextContent("Presupuesto");
    expect(uploadDocumentMock).not.toHaveBeenCalled();
  });

  it("stages and uploads a DOCX contract supported by the backend", async () => {
    uploadDocumentMock.mockResolvedValue({ id: "doc-docx", task_id: "task-docx" });
    getTokenMock.mockResolvedValue("fresh-token-123");
    render(<DocumentUploadDropzone projectId="proj_docx" />);

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    expect(input).toHaveAttribute("accept", ".pdf,.docx,.xlsx,.bc3");
    fireEvent.change(input, {
      target: {
        files: [createFile(
          "contract.docx",
          "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )],
      },
    });

    expect(await screen.findByText("contract.docx")).toBeInTheDocument();
    expect(screen.getByLabelText(/tipo de documento de contract\.docx/i)).toHaveTextContent("Contrato");
    fireEvent.click(screen.getByRole("button", { name: /subir 1 archivo/i }));

    await waitFor(() => {
      expect(uploadDocumentMock).toHaveBeenCalledWith(
        "proj_docx",
        expect.objectContaining({ name: "contract.docx" }),
        "contract",
        { token: "fresh-token-123" },
      );
    });
  });

  it("uploads a DOCX technical specification under its explicit document type", async () => {
    const user = userEvent.setup();
    uploadDocumentMock.mockResolvedValue({ id: "doc-spec", task_id: "task-spec" });
    getTokenMock.mockResolvedValue("fresh-token-123");
    render(<DocumentUploadDropzone projectId="proj_docx" />);

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: {
        files: [createFile(
          "technical-specification.docx",
          "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )],
      },
    });

    const type = await screen.findByLabelText(/tipo de documento de technical-specification\.docx/i);
    await user.click(type);
    await user.click(await screen.findByRole("option", { name: "Especificación técnica" }));
    await user.click(screen.getByRole("button", { name: /subir 1 archivo/i }));

    await waitFor(() => {
      expect(uploadDocumentMock).toHaveBeenCalledWith(
        "proj_docx",
        expect.objectContaining({ name: "technical-specification.docx" }),
        "technical_spec",
        { token: "fresh-token-123" },
      );
    });
  });

  it("rejects an entire mixed batch if any DOCX is assigned to Budget", async () => {
    const user = userEvent.setup();
    render(<DocumentUploadDropzone projectId="proj_docx" />);

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: {
        files: [
          createFile("valid-contract.pdf", "application/pdf"),
          createFile(
            "invalid-budget.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          ),
        ],
      },
    });

    expect(await screen.findByText("valid-contract.pdf")).toBeInTheDocument();
    const type = await screen.findByLabelText(/tipo de documento de invalid-budget\.docx/i);
    await user.click(type);
    await user.click(await screen.findByRole("option", { name: "Presupuesto" }));
    await user.click(screen.getByRole("button", { name: /subir 2 archivos/i }));

    expect(await screen.findByText(/un DOCX no se puede subir como presupuesto/i)).toBeInTheDocument();
    expect(uploadDocumentMock).not.toHaveBeenCalled();
    expect(getTokenMock).not.toHaveBeenCalled();
  });

  it("refuses DOCX as a structured schedule before any upload request", async () => {
    const user = userEvent.setup();
    render(<DocumentUploadDropzone projectId="proj_docx" />);

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: {
        files: [createFile(
          "schedule.docx",
          "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )],
      },
    });

    const type = await screen.findByLabelText(/tipo de documento de schedule\.docx/i);
    await user.click(type);
    await user.click(await screen.findByRole("option", { name: "Cronograma" }));
    await user.click(screen.getByRole("button", { name: /subir 1 archivo/i }));

    expect(await screen.findByText(/un DOCX no se puede subir como cronograma/i)).toBeInTheDocument();
    expect(uploadDocumentMock).not.toHaveBeenCalled();
    expect(getTokenMock).not.toHaveBeenCalled();
  });

  it("uses the provided default document type when a checklist CTA opens upload", async () => {
    render(
      <DocumentUploadDropzone
        projectId="proj_demo_001"
        defaultType="schedule"
      />,
    );

    const dropzone = screen.getByRole("button", { name: /subir documentos/i });
    fireEvent.drop(dropzone, {
      dataTransfer: {
        files: [createFile("lookahead.pdf", "application/pdf")],
      },
    });

    expect(await screen.findByText("lookahead.pdf")).toBeInTheDocument();
    expect(screen.getByLabelText(/tipo de documento de lookahead\.pdf/i)).toHaveTextContent(
      "Cronograma",
    );
  });

  it("uploads staged files sequentially with the selected document type per file", async () => {
    const user = userEvent.setup();
    uploadDocumentMock.mockResolvedValue({ id: "doc-1", task_id: "task-1" });
    getTokenMock.mockResolvedValue("fresh-token-123");

    render(<DocumentUploadDropzone projectId="proj_live_001" />);

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(input, [
      createFile("contract.pdf", "application/pdf"),
      createFile("schedule.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ]);

    const scheduleType = await screen.findByLabelText(/tipo de documento de schedule\.xlsx/i);
    await user.click(scheduleType);
    await user.click(await screen.findByRole("option", { name: "Cronograma" }));
    await user.click(screen.getByRole("button", { name: /subir 2 archivos/i }));

    await waitFor(() => {
      expect(uploadDocumentMock).toHaveBeenNthCalledWith(
        1,
        "proj_live_001",
        expect.objectContaining({ name: "contract.pdf" }),
        "contract",
        { token: "fresh-token-123" },
      );
      expect(uploadDocumentMock).toHaveBeenNthCalledWith(
        2,
        "proj_live_001",
        expect.objectContaining({ name: "schedule.xlsx" }),
        "schedule",
        { token: "fresh-token-123" },
      );
    });
  });

  it("retries only the unaccepted file after a later upload in the batch fails", async () => {
    const user = userEvent.setup();
    uploadDocumentMock
      .mockResolvedValueOnce({ id: "doc-contract", task_id: "task-contract" })
      .mockRejectedValueOnce(new Error("Upload failed: 500"))
      .mockResolvedValueOnce({ id: "doc-budget", task_id: "task-budget" });
    getTokenMock.mockResolvedValue("fresh-token-123");
    const onUploadComplete = vi.fn();
    const onPartialUploadAccepted = vi.fn();

    render(
      <DocumentUploadDropzone
        projectId="proj_partial"
        onUploadComplete={onUploadComplete}
        onPartialUploadAccepted={onPartialUploadAccepted}
      />,
    );

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(input, [
      createFile("accepted-contract.pdf", "application/pdf"),
      createFile(
        "retry-budget.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      ),
    ]);
    await user.click(screen.getByRole("button", { name: /subir 2 archivos/i }));

    expect(await screen.findByText(/1 archivo\(s\) aceptado\(s\); 1 siguen preparados/i)).toBeInTheDocument();
    expect(screen.queryByText("accepted-contract.pdf")).not.toBeInTheDocument();
    expect(screen.getByText("retry-budget.xlsx")).toBeInTheDocument();
    expect(uploadDocumentMock).toHaveBeenCalledTimes(2);
    expect(onPartialUploadAccepted).toHaveBeenCalledTimes(1);
    expect(onUploadComplete).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: /subir 1 archivo/i }));
    await waitFor(() => expect(uploadDocumentMock).toHaveBeenCalledTimes(3));
    expect(uploadDocumentMock).toHaveBeenNthCalledWith(
      3,
      "proj_partial",
      expect.objectContaining({ name: "retry-budget.xlsx" }),
      "budget",
      { token: "fresh-token-123" },
    );
    expect(await screen.findByText(/subida aceptada para 1 archivo\(s\)/i)).toBeInTheDocument();
    expect(screen.queryByText("retry-budget.xlsx")).not.toBeInTheDocument();
    expect(onUploadComplete).toHaveBeenCalledTimes(1);
    expect(onPartialUploadAccepted).toHaveBeenCalledTimes(1);
  });

  it("updates drag state and aria labels during DnD lifecycle", () => {
    render(<DocumentUploadDropzone projectId="proj_demo_001" />);

    const dropzone = screen.getByRole("button", { name: /subir documentos/i });

    fireEvent.dragEnter(dropzone);
    expect(dropzone).toHaveAttribute("data-drag-state", "active");
    expect(dropzone).toHaveAttribute("aria-label", "Suelta los archivos para subirlos");

    fireEvent.dragLeave(dropzone);
    expect(dropzone).toHaveAttribute("data-drag-state", "idle");
    expect(dropzone).toHaveAttribute("aria-label", "Subir documentos");
  });

  it("supports keyboard file selection and announces status in the live region", () => {
    render(<DocumentUploadDropzone projectId="proj_demo_001" />);

    const browseButton = screen.getByRole("button", { name: /examinar archivos/i });
    browseButton.focus();
    fireEvent.keyDown(browseButton, { key: "Enter" });

    expect(screen.getByRole("status")).toHaveTextContent(/selector de archivos abierto/i);
  });

  it("blocks oversize files with exact feedback", async () => {
    render(
      <DocumentUploadDropzone
        projectId="proj_demo_001"
        maxFileSizeBytes={10 * 1024 * 1024}
      />,
    );

    const dropzone = screen.getByRole("button", { name: /subir documentos/i });
    fireEvent.drop(dropzone, {
      dataTransfer: {
        files: [createFile("large.pdf", "application/pdf", 11 * 1024 * 1024)],
      },
    });

    expect(
      await screen.findByText(/el archivo supera el límite de 10 mb: large\.pdf/i),
    ).toBeInTheDocument();
    expect(uploadDocumentMock).not.toHaveBeenCalled();
  });

  it("reports upload acceptance without implying backend processing is finished", async () => {
    uploadDocumentMock.mockResolvedValue({ id: "doc-1", task_id: "task-1" });
    getTokenMock.mockResolvedValue("fresh-token-123");
    const onUploadComplete = vi.fn();

    render(
      <DocumentUploadDropzone
        projectId="proj_live_001"
        onUploadComplete={onUploadComplete}
      />,
    );

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: {
        files: [createFile("contract.pdf", "application/pdf")],
      },
    });
    fireEvent.click(await screen.findByRole("button", { name: /subir 1 archivo/i }));

    await waitFor(() => {
      expect(uploadDocumentMock).toHaveBeenCalledWith(
        "proj_live_001",
        expect.objectContaining({ name: "contract.pdf" }),
        "contract",
        { token: "fresh-token-123" },
      );
    });

    expect(
      await screen.findByText(
        /subida aceptada para 1 archivo\(s\)\. aún falta que se procesen\./i,
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      /subida aceptada/i,
    );
    expect(screen.queryByText(/upload complete!/i)).not.toBeInTheDocument();
    expect(onUploadComplete).toHaveBeenCalledTimes(1);
  });

  it("falls back to the shared auth store path when Clerk cannot supply a fresh token", async () => {
    uploadDocumentMock.mockResolvedValue({ id: "doc-1", task_id: "task-1" });
    getTokenMock.mockResolvedValue(null);

    render(<DocumentUploadDropzone projectId="proj_live_002" />);

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: {
        files: [createFile("contract.pdf", "application/pdf")],
      },
    });
    fireEvent.click(await screen.findByRole("button", { name: /subir 1 archivo/i }));

    await waitFor(() => {
      expect(uploadDocumentMock).toHaveBeenCalledWith(
        "proj_live_002",
        expect.objectContaining({ name: "contract.pdf" }),
        "contract",
        undefined,
      );
    });
  });

  it("explains server upload failures in plain language", async () => {
    // El mensaje real del API termina en punto: el código se lee igual.
    uploadDocumentMock.mockRejectedValue(new Error("La subida falló con el código 409."));
    getTokenMock.mockResolvedValue("fresh-token-123");

    render(<DocumentUploadDropzone projectId="proj_live_003" />);

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: {
        files: [createFile("contract.pdf", "application/pdf")],
      },
    });
    fireEvent.click(await screen.findByRole("button", { name: /subir 1 archivo/i }));

    expect(
      await screen.findByText(/no se pudo completar la subida en este momento/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/el servidor devolvió el código 409 antes de poder poner el archivo en cola/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/inténtalo de nuevo en unos instantes\. si sigue ocurriendo, contacta con soporte\./i),
    ).toBeInTheDocument();
  });

  it("no enseña el texto del navegador cuando la subida se queda sin respuesta", async () => {
    // El navegador devuelve «Failed to fetch»; la interfaz es en español y ese texto no le dice
    // nada a quien está subiendo el contrato.
    uploadDocumentMock.mockRejectedValue(new TypeError("Failed to fetch"));
    getTokenMock.mockResolvedValue("fresh-token-123");

    render(<DocumentUploadDropzone projectId="proj_live_004" />);

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [createFile("contract.pdf", "application/pdf")] },
    });
    fireEvent.click(await screen.findByRole("button", { name: /subir 1 archivo/i }));

    expect(
      await screen.findByText(/no se pudo completar la subida en este momento/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/failed to fetch/i)).not.toBeInTheDocument();
  });

  it("renders the upload surface with high-contrast styling for production readability", () => {
    render(<DocumentUploadDropzone projectId="proj_demo_001" />);

    expect(screen.getByTestId("document-upload-surface")).toHaveClass("bg-background");
    expect(screen.getByTestId("document-upload-surface")).toHaveClass("shadow-sm");
    expect(screen.getByTestId("document-upload-guidance")).toHaveTextContent(
      /los archivos son privados dentro de este proyecto/i,
    );

    const dropzone = screen.getByRole("button", { name: /subir documentos/i });
    expect(dropzone).toHaveClass("bg-background");
    expect(dropzone).toHaveClass("shadow-sm");
    expect(dropzone).toHaveClass("text-foreground");
    expect(dropzone).toHaveClass("min-h-[260px]");
  });

  it("una respuesta perdida no da la subida por aceptada, refresca la lista y no cierra el diálogo", async () => {
    const user = userEvent.setup();
    const estadoDesconocido = Object.assign(
      new Error(
        "No sabemos si la subida llegó: el servidor no respondió. Revisa la lista de documentos antes de volver a subir el archivo.",
      ),
      { name: "UploadUnknownStateError" },
    );
    uploadDocumentMock.mockRejectedValueOnce(estadoDesconocido);
    getTokenMock.mockResolvedValue("fresh-token-123");
    const onUploadComplete = vi.fn();
    const onPartialUploadAccepted = vi.fn();

    render(
      <DocumentUploadDropzone
        projectId="proj_incierto"
        onUploadComplete={onUploadComplete}
        onPartialUploadAccepted={onPartialUploadAccepted}
      />,
    );

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(input, [createFile("dudoso.pdf", "application/pdf")]);
    await user.click(screen.getByRole("button", { name: /subir 1 archivo/i }));

    expect(
      await screen.findByText(/no sabemos si la subida llegó: el servidor no respondió/i),
    ).toBeInTheDocument();
    // Ni «no se pudo completar» ni «subida aceptada»: no consta ninguna de las dos cosas.
    expect(screen.queryByText(/subida aceptada/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/no se pudo completar la subida/i)).not.toBeInTheDocument();
    // Un solo intento, el registro se refresca y el diálogo sigue abierto con el archivo dentro.
    expect(uploadDocumentMock).toHaveBeenCalledTimes(1);
    expect(onPartialUploadAccepted).toHaveBeenCalledTimes(1);
    expect(onUploadComplete).not.toHaveBeenCalled();
    expect(screen.getByText("dudoso.pdf")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /subir 1 archivo/i })).toBeInTheDocument();
  });

  it("en un lote, un archivo con estado incierto no se reintenta solo y avisa de comprobar la lista", async () => {
    const user = userEvent.setup();
    uploadDocumentMock
      .mockResolvedValueOnce({ id: "doc-ok", task_id: "task-ok" })
      .mockRejectedValueOnce(
        Object.assign(new Error("No sabemos si la subida llegó: el servidor no respondió."), {
          name: "UploadUnknownStateError",
        }),
      );
    getTokenMock.mockResolvedValue("fresh-token-123");
    const onPartialUploadAccepted = vi.fn();

    render(
      <DocumentUploadDropzone
        projectId="proj_lote"
        onPartialUploadAccepted={onPartialUploadAccepted}
      />,
    );

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(input, [
      createFile("primero.pdf", "application/pdf"),
      createFile("segundo.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ]);
    await user.click(screen.getByRole("button", { name: /subir 2 archivos/i }));

    expect(
      await screen.findByText(/1 archivo\(s\) aceptado\(s\); 1 siguen preparados/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/comprueba en la lista si el archivo llegó antes de reintentar/i)).toBeInTheDocument();
    // El que quedó en estado incierto sigue preparado; no se reenvía solo.
    expect(screen.getByText("segundo.xlsx")).toBeInTheDocument();
    expect(uploadDocumentMock).toHaveBeenCalledTimes(2);
    expect(onPartialUploadAccepted).toHaveBeenCalledTimes(1);
  });

  it("respuesta aceptada con cuerpo ilegible: sale de la cola, se dice aceptada y se pide revisar la lista", async () => {
    const user = userEvent.setup();
    uploadDocumentMock.mockRejectedValueOnce(
      Object.assign(
        new Error(
          "El servidor aceptó la subida, pero no se pudo leer su respuesta. Revisa la lista de documentos antes de volver a subir el archivo.",
        ),
        { name: "UploadAcceptedWithoutDetailsError" },
      ),
    );
    getTokenMock.mockResolvedValue("fresh-token-123");
    const onUploadComplete = vi.fn();

    render(
      <DocumentUploadDropzone projectId="proj_ilegible" onUploadComplete={onUploadComplete} />,
    );

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(input, [createFile("aceptado.pdf", "application/pdf")]);
    await user.click(screen.getByRole("button", { name: /subir 1 archivo/i }));

    expect(
      await screen.findByText(/subida aceptada para 1 archivo\(s\)/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/no se pudo leer la respuesta del servidor/i)).toBeInTheDocument();
    // El archivo aceptado sale de la cola: no se vuelve a subir.
    expect(screen.queryByText("aceptado.pdf")).not.toBeInTheDocument();
    expect(uploadDocumentMock).toHaveBeenCalledTimes(1);
    expect(onUploadComplete).toHaveBeenCalledTimes(1);
  });

  it("si el refresco de la lista falla, el estado incierto se sigue diciendo y la interfaz no se rompe", async () => {
    const user = userEvent.setup();
    uploadDocumentMock.mockRejectedValueOnce(
      Object.assign(new Error("No sabemos si la subida llegó: el servidor no respondió."), {
        name: "UploadUnknownStateError",
      }),
    );
    getTokenMock.mockResolvedValue("fresh-token-123");
    const onPartialUploadAccepted = vi.fn(() => {
      throw new Error("el refresco falló");
    });

    render(
      <DocumentUploadDropzone
        projectId="proj_refresco_roto"
        onPartialUploadAccepted={onPartialUploadAccepted}
      />,
    );

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(input, [createFile("dudoso.pdf", "application/pdf")]);
    await user.click(screen.getByRole("button", { name: /subir 1 archivo/i }));

    expect(
      await screen.findByText(/no sabemos si la subida llegó: el servidor no respondió/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/no se pudo actualizar la lista/i)).toBeInTheDocument();
    // El archivo sigue preparado y no se ha reintentado solo.
    expect(screen.getByText("dudoso.pdf")).toBeInTheDocument();
    expect(uploadDocumentMock).toHaveBeenCalledTimes(1);
  });

  it("un 500 del servidor se trata como estado incierto: refresca la lista y no invita a reintentar", async () => {
    const user = userEvent.setup();
    uploadDocumentMock.mockRejectedValueOnce(
      Object.assign(
        new Error(
          "No sabemos si la subida llegó: el servidor falló con el código 500. Revisa la lista de documentos antes de volver a subir el archivo.",
        ),
        { name: "UploadUnknownStateError" },
      ),
    );
    getTokenMock.mockResolvedValue("fresh-token-123");
    const onUploadComplete = vi.fn();
    const onPartialUploadAccepted = vi.fn();

    render(
      <DocumentUploadDropzone
        projectId="proj_500"
        onUploadComplete={onUploadComplete}
        onPartialUploadAccepted={onPartialUploadAccepted}
      />,
    );

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(input, [createFile("contrato.pdf", "application/pdf")]);
    await user.click(screen.getByRole("button", { name: /subir 1 archivo/i }));

    expect(await screen.findByText(/el servidor falló con el código 500/i)).toBeInTheDocument();
    expect(screen.getByText(/revisa la lista de documentos antes de volver a subir/i)).toBeInTheDocument();
    // Ni «no se pudo completar» ni «inténtalo de nuevo»: no se invita a repetir a ciegas.
    expect(screen.queryByText(/no se pudo completar la subida/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/inténtalo de nuevo en unos instantes/i)).not.toBeInTheDocument();
    // El registro se refresca y el archivo sigue preparado, sin reenvío automático.
    expect(onPartialUploadAccepted).toHaveBeenCalledTimes(1);
    expect(onUploadComplete).not.toHaveBeenCalled();
    expect(screen.getByText("contrato.pdf")).toBeInTheDocument();
    expect(uploadDocumentMock).toHaveBeenCalledTimes(1);
  });

  it("no anuncia «lista actualizada» hasta que el refresco termina, y lo dice si falla", async () => {
    const user = userEvent.setup();
    uploadDocumentMock.mockRejectedValue(
      Object.assign(new Error("No sabemos si la subida llegó: el servidor no respondió."), {
        name: "UploadUnknownStateError",
      }),
    );
    getTokenMock.mockResolvedValue("fresh-token-123");

    // Refresco asíncrono que tarda: mientras está pendiente no se puede afirmar nada.
    let resolver: () => void = () => {};
    const onPartialUploadAccepted = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolver = resolve;
        }),
    );

    render(
      <DocumentUploadDropzone
        projectId="proj_refresco_lento"
        onPartialUploadAccepted={onPartialUploadAccepted}
      />,
    );

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(input, [createFile("dudoso.pdf", "application/pdf")]);
    await user.click(screen.getByRole("button", { name: /subir 1 archivo/i }));

    // Pendiente: se dice que se está actualizando, nunca que ya está actualizada.
    expect(
      await screen.findByText(/actualizando la lista para comprobar si el archivo llegó/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/lista actualizada/i)).not.toBeInTheDocument();

    resolver();

    expect(
      await screen.findByText(/lista actualizada: comprueba si el archivo llegó/i),
    ).toBeInTheDocument();
  });

  it("si el refresco asíncrono falla, dice que no se pudo actualizar y no afirma que la lista esté al día", async () => {
    const user = userEvent.setup();
    uploadDocumentMock.mockRejectedValueOnce(
      Object.assign(new Error("No sabemos si la subida llegó: el servidor no respondió."), {
        name: "UploadUnknownStateError",
      }),
    );
    getTokenMock.mockResolvedValue("fresh-token-123");
    const onPartialUploadAccepted = vi.fn(() => Promise.reject(new Error("el GET falló")));

    render(
      <DocumentUploadDropzone
        projectId="proj_refresco_falla"
        onPartialUploadAccepted={onPartialUploadAccepted}
      />,
    );

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(input, [createFile("dudoso.pdf", "application/pdf")]);
    await user.click(screen.getByRole("button", { name: /subir 1 archivo/i }));

    expect(
      await screen.findByText(/no se pudo actualizar la lista: comprueba a mano si el archivo llegó/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/lista actualizada/i)).not.toBeInTheDocument();
    expect(screen.getByText("dudoso.pdf")).toBeInTheDocument();
  });
});
