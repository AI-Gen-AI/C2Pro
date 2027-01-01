"use client";

import { useRef, useState, type DragEvent, type KeyboardEvent } from "react";
import { FileText, Loader2, Upload, X } from "lucide-react";
import { useAuth } from "@clerk/nextjs";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { uploadDocument } from "@/lib/api";
import type { DocumentType } from "@/lib/api/generated/models";
import { formatFileSize } from "@/types/document";

const ALLOWED_EXTENSIONS = new Set(["pdf", "docx", "xlsx", "bc3"]);
const DOCUMENT_TYPES: { value: DocumentType; label: string }[] = [
  { value: "contract", label: "Contrato" },
  { value: "budget", label: "Presupuesto" },
  { value: "schedule", label: "Cronograma" },
  { value: "drawing", label: "Plano" },
  { value: "specification", label: "Especificación" },
  { value: "technical_spec", label: "Especificación técnica" },
  { value: "other", label: "Otro" },
];

type StagedUpload = {
  id: string;
  file: File;
  documentType: DocumentType;
};

type DocumentUploadDropzoneProps = {
  projectId: string;
  maxFileSizeBytes?: number;
  defaultType?: DocumentType;
  onUploadComplete?: () => void | Promise<unknown>;
  onPartialUploadAccepted?: () => void | Promise<unknown>;
};

function getExtension(fileName: string): string {
  const parts = fileName.split(".");
  return parts.length > 1 ? parts[parts.length - 1]!.toLowerCase() : "";
}

function defaultDocumentTypeForFile(fileName: string): DocumentType {
  const extension = getExtension(fileName);
  if (extension === "pdf" || extension === "docx") {
    return "contract";
  }
  if (extension === "xlsx" || extension === "bc3") {
    return "budget";
  }
  return "other";
}

/**
 * Textos del navegador para una petición que se quedó sin respuesta. No se enseñan: la interfaz
 * habla español y «Failed to fetch» no le dice nada a quien está subiendo un contrato.
 */
const BROWSER_NETWORK_ERROR_TEXT = [
  /failed to fetch/i,
  /networkerror/i,
  /network error/i,
  /load failed/i,
  /network request failed/i,
  /aborted/i,
];

function isUnknownUploadState(error: unknown): boolean {
  return error instanceof Error && error.name === "UploadUnknownStateError";
}

function isAcceptedWithoutDetails(error: unknown): boolean {
  return error instanceof Error && error.name === "UploadAcceptedWithoutDetailsError";
}

function formatUploadFailureMessage(error: unknown): string {
  // Estado incierto: no se sabe si el servidor guardó el archivo. El mensaje lo dice tal cual y
  // no se adorna con «no se pudo completar», que afirmaría algo que no consta.
  if (isUnknownUploadState(error)) {
    return (error as Error).message;
  }

  const rawMessage = error instanceof Error ? error.message : "";
  // El mensaje del API termina en punto («La subida falló con el código 409.»), así que el
  // código se busca al final con punto opcional.
  const statusMatch = rawMessage.match(/(\d{3})\.?$/);

  if (statusMatch) {
    return [
      "No se pudo completar la subida en este momento.",
      `El servidor devolvió el código ${statusMatch[1]} antes de poder poner el archivo en cola.`,
      "Inténtalo de nuevo en unos instantes. Si sigue ocurriendo, contacta con soporte.",
    ].join(" ");
  }

  if (rawMessage.length > 0 && !BROWSER_NETWORK_ERROR_TEXT.some((pattern) => pattern.test(rawMessage))) {
    return `No se pudo completar la subida en este momento. ${rawMessage}`;
  }

  return [
    "No se pudo completar la subida en este momento.",
    "No se ha podido confirmar con el servidor.",
    "Inténtalo de nuevo en unos instantes.",
  ].join(" ");
}

export function DocumentUploadDropzone({
  projectId,
  maxFileSizeBytes,
  defaultType,
  onUploadComplete,
  onPartialUploadAccepted,
}: DocumentUploadDropzoneProps) {
  const { getToken } = useAuth();
  const [dragState, setDragState] = useState<"idle" | "active">("idle");
  const [message, setMessage] = useState<string>("");
  const [statusMessage, setStatusMessage] = useState<string>("");
  const [uploading, setUploading] = useState(false);
  const [stagedUploads, setStagedUploads] = useState<StagedUpload[]>([]);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const ariaLabel =
    dragState === "active" ? "Suelta los archivos para subirlos" : "Subir documentos";

  const stageFiles = (files: File[]): void => {
    if (files.length === 0) {
      setMessage("No hay archivos seleccionados");
      return;
    }

    if (maxFileSizeBytes) {
      const oversize = files.find((file) => file.size > maxFileSizeBytes);
      if (oversize) {
        const sizeMb = Math.round(maxFileSizeBytes / (1024 * 1024));
        setMessage(`El archivo supera el límite de ${sizeMb} MB: ${oversize.name}`);
        return;
      }
    }

    const invalid = files.find((file) => !ALLOWED_EXTENSIONS.has(getExtension(file.name)));
    if (invalid) {
      const ext = getExtension(invalid.name) || "desconocido";
      setMessage(`Tipo de archivo no admitido: .${ext}. Se admiten: PDF, DOCX, XLSX, BC3`);
      return;
    }

    setStagedUploads((current) => [
      ...current,
      ...files.map((file, index) => ({
        id: `${file.name}-${file.size}-${file.lastModified}-${index}`,
        file,
        documentType: defaultType ?? defaultDocumentTypeForFile(file.name),
      })),
    ]);
    setMessage(`${files.length} archivo(s) preparado(s). Confirma el tipo de cada documento antes de subirlos.`);
    setStatusMessage(`${files.length} archivo(s) preparado(s) para subir`);
  };

  const updateStagedDocumentType = (id: string, documentType: DocumentType): void => {
    setStagedUploads((current) =>
      current.map((item) => (item.id === id ? { ...item, documentType } : item)),
    );
  };

  const removeStagedUpload = (id: string): void => {
    setStagedUploads((current) => current.filter((item) => item.id !== id));
  };

  /**
   * Refresca el registro y no afirma nada hasta conocer el resultado. El callback puede devolver
   * una promesa (el `refetch` real lo es): «lista actualizada» solo se dice cuando ha terminado
   * bien, porque quien lo lee decide con eso si vuelve a subir un archivo que quizá ya está dentro.
   */
  const refreshRegister = async (
    refresh: (() => void | Promise<unknown>) | undefined,
    messages: { pending: string; ok: string; fail: string },
  ): Promise<void> => {
    setStatusMessage(messages.pending);
    try {
      await refresh?.();
      setStatusMessage(messages.ok);
    } catch {
      setStatusMessage(messages.fail);
    }
  };

  const uploadStagedFiles = async (): Promise<void> => {
    if (stagedUploads.length === 0) {
      setMessage("No hay archivos seleccionados");
      return;
    }

    // Match the backend upload gate: DOCX is a textual source, never a structured
    // budget or schedule. Validate the whole batch BEFORE sending any request.
    const incompatibleDocx = stagedUploads.find(
      ({ file, documentType }) =>
        getExtension(file.name) === "docx" &&
        (documentType === "budget" || documentType === "schedule"),
    );
    if (incompatibleDocx) {
      setMessage(
        `Un DOCX no se puede subir como ${DOCUMENT_TYPES.find((type) => type.value === incompatibleDocx.documentType)?.label.toLowerCase() ?? incompatibleDocx.documentType}. Elige Contrato o Especificación, o sube un XLSX/BC3 para datos estructurados.`,
      );
      return;
    }

    setUploading(true);
    setMessage(`Subiendo ${stagedUploads.length} archivo(s)...`);

    // Upload requests are sequential, not one atomic backend transaction. Retain
    // only requests that have not been accepted if a later request fails, so
    // retrying cannot create duplicate documents/revisions for earlier successes.
    const acceptedUploads: StagedUpload[] = [];
    let acceptedWithoutDetails = 0;
    try {
      for (const staged of stagedUploads) {
        const { file, documentType } = staged;
        setStatusMessage(`Subiendo: ${file.name}`);
        const freshToken = await getToken();
        try {
          await uploadDocument(
            projectId,
            file,
            documentType,
            freshToken ? { token: freshToken } : undefined,
          );
        } catch (error) {
          // 2xx con cuerpo ilegible: el servidor aceptó, así que el archivo sale de la cola. No se
          // vuelve a subir; se pide mirar la lista para saber cuál es.
          if (!isAcceptedWithoutDetails(error)) {
            throw error;
          }
          acceptedWithoutDetails += 1;
        }
        acceptedUploads.push(staged);
      }
      setMessage(
        acceptedWithoutDetails > 0
          ? `Subida aceptada para ${stagedUploads.length} archivo(s). De ${acceptedWithoutDetails} no se pudo leer la respuesta del servidor: revisa la lista de documentos. Aún falta que se procesen.`
          : `Subida aceptada para ${stagedUploads.length} archivo(s). Aún falta que se procesen.`,
      );
      setStagedUploads([]);
      // «Subida aceptada» es cierto pase lo que pase con la lista: aquí no se afirma nada de ella.
      setStatusMessage("Subida aceptada");
      void refreshRegister(onUploadComplete, {
        pending: "Subida aceptada; actualizando la lista…",
        ok: "Subida aceptada",
        fail: "Subida aceptada; no se pudo actualizar la lista",
      });
    } catch (error) {
      if (acceptedUploads.length > 0) {
        const remainingCount = stagedUploads.length - acceptedUploads.length;
        setStagedUploads((current) =>
          current.filter((item) => !acceptedUploads.includes(item)),
        );
        const comoReintentar = isUnknownUploadState(error)
          ? "Comprueba en la lista si el archivo llegó antes de reintentar los restantes."
          : "Reintenta solo los archivos restantes.";
        setMessage(
          `${acceptedUploads.length} archivo(s) aceptado(s); ${remainingCount} siguen preparados. ${formatUploadFailureMessage(error)} ${comoReintentar}`,
        );
        // A partial success refreshes the document register but MUST NOT close
        // the parent's upload dialog: its remaining staged files need retry.
        await refreshRegister(onPartialUploadAccepted, {
          pending: `${acceptedUploads.length} aceptados; ${remainingCount} pendientes. Actualizando la lista…`,
          ok: `${acceptedUploads.length} aceptados; ${remainingCount} pendientes (lista actualizada)`,
          fail: `${acceptedUploads.length} aceptados; ${remainingCount} pendientes (no se pudo actualizar la lista)`,
        });
      } else if (isUnknownUploadState(error)) {
        // Ni aceptada ni fallida: se refresca el registro para que se pueda comprobar y el
        // diálogo sigue abierto con el archivo preparado, sin reintentar a ciegas.
        setMessage(formatUploadFailureMessage(error));
        await refreshRegister(onPartialUploadAccepted, {
          pending: "Actualizando la lista para comprobar si el archivo llegó…",
          ok: "Lista actualizada: comprueba si el archivo llegó antes de reintentar",
          fail: "No se pudo actualizar la lista: comprueba a mano si el archivo llegó antes de reintentar",
        });
      } else {
        setMessage(formatUploadFailureMessage(error));
        setStatusMessage("");
      }
    } finally {
      setUploading(false);
    }
  };

  const onDrop = (event: DragEvent<HTMLButtonElement>): void => {
    event.preventDefault();
    event.stopPropagation();
    setDragState("idle");
    const files = Array.from(event.dataTransfer.files ?? []);
    stageFiles(files);
  };

  const onDragEnter = (event: DragEvent<HTMLButtonElement>): void => {
    event.preventDefault();
    setDragState("active");
  };

  const onDragOver = (event: DragEvent<HTMLButtonElement>): void => {
    event.preventDefault();
    setDragState("active");
  };

  const onDragLeave = (event: DragEvent<HTMLButtonElement>): void => {
    event.preventDefault();
    setDragState("idle");
  };

  const openPicker = (): void => {
    setStatusMessage("Selector de archivos abierto");
    inputRef.current?.click();
  };

  const onBrowseKeyDown = (event: KeyboardEvent<HTMLButtonElement>): void => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      openPicker();
    }
  };

  return (
    <section
      className="overflow-hidden rounded-[28px] border border-border/70 bg-background shadow-sm"
      data-project-id={projectId}
      data-testid="document-upload-surface"
    >
      {/* Drop zone */}
      <button
        type="button"
        aria-label={ariaLabel}
        data-drag-state={dragState}
        onDragEnter={onDragEnter}
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        className={`min-h-[260px] w-full bg-background px-6 py-10 text-center text-foreground shadow-sm transition-colors ${
          dragState === "active"
            ? "border-b-2 border-dashed border-primary bg-primary/5 text-primary"
            : "border-b border-dashed border-border/60 hover:bg-muted/20"
        }`}
      >
        {uploading ? (
          <div className="flex flex-col items-center justify-center">
            <Loader2 className="mb-4 h-12 w-12 animate-spin text-primary" />
            <p className="text-base font-semibold tracking-tight">Subiendo tus archivos…</p>
            <p className="mt-1 text-sm text-muted-foreground">Puede tardar unos instantes</p>
          </div>
        ) : (
          <>
            <div className="mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-full border border-border/70 bg-muted text-foreground shadow-sm">
              <Upload className="h-7 w-7" />
            </div>
            <p className="text-lg font-semibold tracking-tight">Arrastra y suelta los archivos aquí</p>
            <p className="mt-2 text-sm text-muted-foreground">
              Sube contratos, cronogramas, presupuestos o archivos BC3 de este proyecto.
            </p>
            <p className="mt-4 text-xs font-medium uppercase tracking-[0.22em] text-muted-foreground/70">
              PDF · DOCX · XLSX · BC3
            </p>
          </>
        )}
      </button>

      {stagedUploads.length > 0 ? (
        <div className="space-y-3 border-b border-border/70 px-5 py-4">
          {stagedUploads.map((staged) => (
            <div
              key={staged.id}
              className="grid gap-3 rounded-2xl border border-border/70 bg-muted/20 p-3 sm:grid-cols-[1fr_180px_auto] sm:items-center"
            >
              <div className="flex min-w-0 items-center gap-3">
                <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border bg-background">
                  <FileText className="h-4 w-4" />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium text-foreground">
                    {staged.file.name}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {formatFileSize(staged.file.size)}
                  </p>
                </div>
              </div>
              <Select
                value={staged.documentType}
                onValueChange={(value) =>
                  updateStagedDocumentType(staged.id, value as DocumentType)
                }
                disabled={uploading}
              >
                <SelectTrigger
                  aria-label={`Tipo de documento de ${staged.file.name}`}
                  className="h-10 rounded-xl bg-background"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {DOCUMENT_TYPES.map((type) => (
                    <SelectItem key={type.value} value={type.value}>
                      {type.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Button
                type="button"
                variant="outline"
                size="icon"
                aria-label={`Quitar ${staged.file.name}`}
                className="rounded-xl"
                disabled={uploading}
                onClick={() => removeStagedUpload(staged.id)}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>
          ))}
        </div>
      ) : null}

      {/* Footer: privacy badge + browse button */}
      <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
        <div
          className="rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-700"
          data-testid="document-upload-guidance"
        >
          Los archivos son privados dentro de este proyecto.
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            onClick={openPicker}
            onKeyDown={onBrowseKeyDown}
            disabled={uploading}
            variant="outline"
          >
            <Upload className="mr-2 h-4 w-4" />
            Examinar archivos
          </Button>
          <Button
            type="button"
            onClick={() => void uploadStagedFiles()}
            disabled={uploading || stagedUploads.length === 0}
            variant="default"
          >
            {uploading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
            Subir {stagedUploads.length} archivo{stagedUploads.length === 1 ? "" : "s"}
          </Button>
        </div>
      </div>

      <input
        ref={inputRef}
        type="file"
        multiple
        accept=".pdf,.docx,.xlsx,.bc3"
        className="sr-only"
        disabled={uploading}
        onChange={(event) => {
          stageFiles(Array.from(event.target.files ?? []));
          event.currentTarget.value = "";
        }}
      />

      <p role="status" aria-live="polite" className="sr-only">
        {statusMessage}
      </p>
      {message ? (
        <div className="mx-5 mb-4 rounded-2xl border border-border/70 bg-muted/30 px-4 py-3 text-sm text-foreground">
          {message}
        </div>
      ) : null}
    </section>
  );
}
