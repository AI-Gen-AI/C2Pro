"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  WBS_TEMPLATE_CSV,
  describeDiagnostic,
  describeSourceRef,
  plural,
} from "./wbsImportMessages";
import { uploadDocument } from "@/lib/api";
import { getAuthContextKey } from "@/lib/api/auth-refresh";
import { listDocumentRevisionStatusesEndpointApiV1DocumentsDocumentIdRevisionsGet as listRevisions } from "@/lib/api/generated/documents/documents";
import {
  createWbsImportApiV1ProjectsProjectIdWbsImportsPost as parseSource,
  createWbsImportCandidateApiV1ProjectsProjectIdWbsImportsImportIdCandidatesPost as createCandidate,
} from "@/lib/api/generated/wbs-import/wbs-import";
import type { WBSImportResponse } from "@/lib/api/generated/models";

const MAX_FILE_BYTES = 10 * 1024 * 1024;
const PREVIEW_LIMIT = 12;
const DIAGNOSTIC_LIMIT = 25;

function snapshotRows(snapshot: WBSImportResponse["snapshot"]) {
  if (!Array.isArray(snapshot.rows)) return [];
  return snapshot.rows.flatMap((value: unknown) => {
    if (typeof value !== "object" || value === null) return [];
    const row = value as Record<string, unknown>;
    if (typeof row.source_ref !== "string") return [];
    return [
      {
        ref: row.source_ref,
        code:
          typeof row.normalized_code === "string"
            ? row.normalized_code
            : "Sin código",
        name: typeof row.name === "string" ? row.name : "Sin nombre",
        parent:
          typeof row.parent_source_ref === "string"
            ? row.parent_source_ref
            : null,
      },
    ];
  });
}

export function WBSImportEntry({
  projectId,
  disabled,
  onDraftCreated,
}: {
  projectId: string;
  disabled: boolean;
  onDraftCreated: (id: string) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [documentId, setDocumentId] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [result, setResult] = useState<WBSImportResponse | null>(null);
  const [busy, setBusy] = useState<"parse" | "draft" | null>(null);
  const [draftAttempted, setDraftAttempted] = useState(false);
  const [draftCreated, setDraftCreated] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef<AbortController | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const [templateUrl, setTemplateUrl] = useState<string | null>(null);
  useEffect(() => {
    if (typeof URL.createObjectURL !== "function") return;
    const url = URL.createObjectURL(
      new Blob(["\uFEFF", WBS_TEMPLATE_CSV], {
        type: "text/csv;charset=utf-8",
      }),
    );
    setTemplateUrl(url);
    return () => URL.revokeObjectURL(url);
  }, []);
  useLayoutEffect(() => () => inFlight.current?.abort(), []);

  function start() {
    const controller = new AbortController();
    const context = getAuthContextKey();
    inFlight.current = controller;
    return {
      signal: controller.signal,
      current: () =>
        !controller.signal.aborted && getAuthContextKey() === context,
      finish: () => {
        if (inFlight.current === controller) inFlight.current = null;
        if (!controller.signal.aborted) setBusy(null);
      },
    };
  }

  function selectFile(next: File | null) {
    setDocumentId(null);
    setResult(null);
    setDraftAttempted(false);
    setDraftCreated(false);
    setError(null);
    setFile(null);
    setTitle("");
    if (!next) return;
    if (
      !/\.(xlsx|csv|json)$/i.test(next.name) ||
      next.size === 0 ||
      next.size > MAX_FILE_BYTES
    ) {
      setError(
        "Selecciona un archivo XLSX, CSV o JSON no vacío de hasta 10 MB.",
      );
      return;
    }
    setFile(next);
    setTitle(`WBS: ${next.name.replace(/\.[^.]+$/, "")}`.slice(0, 300));
  }

  async function prepare() {
    if (!file || disabled || inFlight.current || result) return;
    const operation = start();
    setBusy("parse");
    setError(null);
    let uploadedId = documentId;
    try {
      if (!uploadedId) {
        const uploaded = await uploadDocument(projectId, file, "wbs");
        if (!operation.current()) return;
        uploadedId = uploaded.id;
        setDocumentId(uploadedId);
      }
      const revisions = await listRevisions(uploadedId, operation.signal);
      if (!operation.current()) return;
      // The upload created a new document. Pin its first immutable revision, never
      // whatever may happen to be current by the time the parser runs.
      const initial = revisions.find((revision) => revision.rev_no === 1);
      if (!initial?.revision_id)
        throw new Error("Initial upload revision could not be verified");
      const parsed = await parseSource(
        projectId,
        {
          document_id: uploadedId,
          revision_id: initial.revision_id,
        },
        operation.signal,
      );
      if (!operation.current()) return;
      if (
        parsed.project_id !== projectId ||
        parsed.document_id !== uploadedId ||
        parsed.revision_id !== initial.revision_id
      ) {
        throw new Error("Parsed revision does not match the selected upload");
      }
      setResult(parsed);
    } catch {
      if (operation.current())
        setError(
          uploadedId
            ? "El archivo está cargado, pero no se pudo leer. Puedes reintentar sin cargarlo de nuevo."
            : "No se pudo confirmar la carga. Comprueba Documentos antes de volver a cargar el archivo.",
        );
    } finally {
      operation.finish();
    }
  }

  const canCreate =
    result !== null &&
    result.blocking_count === 0 &&
    result.row_count > 0 &&
    (result.status === "READY" || result.status === "READY_WITH_WARNINGS");

  async function createDraft() {
    if (
      !result ||
      !canCreate ||
      disabled ||
      inFlight.current ||
      draftAttempted ||
      !title.trim()
    )
      return;
    const operation = start();
    setBusy("draft");
    setDraftAttempted(true);
    setError(null);
    try {
      const draft = await createCandidate(
        projectId,
        result.id,
        { title: title.trim() },
        operation.signal,
      );
      if (!operation.current()) return;
      if (
        draft.source_import_id !== result.id ||
        draft.status !== "DRAFT" ||
        !draft.change_set_id
      ) {
        throw new Error("Candidate creation could not be verified");
      }
      setDraftCreated(true);
      onDraftCreated(draft.change_set_id);
    } catch (cause) {
      if (!operation.current()) return;
      const code = (
        cause as { response?: { data?: { error_code?: unknown } } } | null
      )?.response?.data?.error_code;
      setError(
        code === "WBS_IMPORT_BASELINE_EXISTS"
          ? "Ya hay una WBS aprobada. Esta importación no puede sustituirla."
          : "No se pudo confirmar el borrador. Revisa los cambios de WBS antes de volver a intentarlo.",
      );
    } finally {
      operation.finish();
    }
  }

  const rows = result ? snapshotRows(result.snapshot) : [];

  return (
    <section
      className="space-y-3 rounded-lg border p-4"
      aria-labelledby="wbs-import-title"
    >
      <div className="space-y-1">
        <h3 id="wbs-import-title" className="font-semibold">
          Cargar una WBS
        </h3>
        <p className="text-sm text-muted-foreground">
          Revisa tu archivo antes de crear un borrador editable. La carga no
          aprueba la WBS.
        </p>
      </div>
      <div className="space-y-2">
        <Label htmlFor="wbs-import-file">Archivo de estructura</Label>
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={picker}
            id="wbs-import-file"
            type="file"
            accept=".xlsx,.csv,.json"
            aria-describedby="wbs-import-help"
            className="sr-only"
            tabIndex={-1}
            disabled={disabled || busy !== null}
            onChange={(event) => selectFile(event.target.files?.[0] ?? null)}
          />
          <Button
            type="button"
            variant="outline"
            onClick={() => picker.current?.click()}
            disabled={disabled || busy !== null}
          >
            Seleccionar archivo
          </Button>
          <span className="min-w-0 break-words text-sm text-muted-foreground">
            {file ? file.name : "Ningún archivo seleccionado"}
          </span>
          {!result ? (
            <Button
              type="button"
              variant="outline"
              onClick={() => void prepare()}
              disabled={disabled || busy !== null || !file}
            >
              {documentId ? "Reintentar lectura" : "Cargar y revisar"}
            </Button>
          ) : null}
        </div>
        <p id="wbs-import-help" className="text-xs text-muted-foreground">
          XLSX, CSV o JSON (hasta 10 MB). En Excel o CSV, usa la columna name y,
          para indicar la jerarquía, level o parent_code.
          {templateUrl ? (
            <>
              {" "}
              <a
                href={templateUrl}
                download="plantilla-wbs.csv"
                className="underline"
              >
                Descargar plantilla de ejemplo
              </a>
            </>
          ) : null}
        </p>
      </div>
      {busy ? (
        <p role="status" className="text-sm">
          {busy === "parse" ? "Leyendo la WBS…" : "Creando el borrador…"}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="break-words text-sm text-destructive">
          {error}
        </p>
      ) : null}
      {result ? (
        <div className="space-y-3 rounded-md bg-muted/40 p-3">
          <div className="space-y-1">
            <h4 className="break-words text-sm font-semibold">
              Vista previa: {file?.name}
            </h4>
            <p role="status" className="text-sm text-muted-foreground">
              {plural(result.row_count, "fila", "filas")} ·{" "}
              {plural(result.warning_count, "aviso", "avisos")} ·{" "}
              {result.blocking_count === 1
                ? "1 error que impide crear el borrador"
                : `${result.blocking_count} errores que impiden crear el borrador`}
            </p>
          </div>
          {result.diagnostics.length ? (
            <ul
              aria-label="Diagnóstico del archivo"
              className="max-h-40 list-disc space-y-1 overflow-auto pl-5 text-sm"
            >
              {result.diagnostics
                .slice(0, DIAGNOSTIC_LIMIT)
                .map((item, index) => (
                  <li key={index} className="break-words">
                    <strong>
                      {item.severity === "WARNING" ? "Aviso" : "Error"}:
                    </strong>{" "}
                    {describeDiagnostic(item)}
                  </li>
                ))}
              {result.diagnostics.length > DIAGNOSTIC_LIMIT ? (
                <li>
                  Se muestran los primeros {DIAGNOSTIC_LIMIT} diagnósticos.
                </li>
              ) : null}
            </ul>
          ) : null}
          {rows.length ? (
            <ul
              aria-label="Primeras filas de la WBS"
              className="max-h-44 divide-y overflow-auto rounded border bg-background text-sm"
            >
              {rows.slice(0, PREVIEW_LIMIT).map((row) => (
                <li key={row.ref} className="break-words px-3 py-1.5">
                  <span className="font-medium">
                    {row.code}: {row.name}
                  </span>{" "}
                  <span className="text-xs text-muted-foreground">
                    ({describeSourceRef(row.ref) ?? row.ref}
                    {row.parent
                      ? `, depende de ${describeSourceRef(row.parent) ?? row.parent}`
                      : ""}
                    )
                  </span>
                </li>
              ))}
              {rows.length > PREVIEW_LIMIT ? (
                <li className="px-3 py-1.5 text-muted-foreground">
                  Se muestran las primeras {PREVIEW_LIMIT} filas.
                </li>
              ) : null}
            </ul>
          ) : null}
          {!canCreate ? (
            <p className="text-sm">
              Corrige el archivo y selecciona la nueva versión para volver a
              revisar.
            </p>
          ) : null}
          {canCreate && !draftAttempted ? (
            <div className="space-y-2">
              <Label htmlFor="wbs-import-draft-title">
                Título del borrador
              </Label>
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  id="wbs-import-draft-title"
                  className="min-w-0 max-w-sm"
                  value={title}
                  maxLength={300}
                  onChange={(event) => setTitle(event.target.value)}
                  disabled={disabled}
                />
                <Button
                  type="button"
                  onClick={() => void createDraft()}
                  disabled={disabled || busy !== null || !title.trim()}
                >
                  Crear borrador editable
                </Button>
              </div>
            </div>
          ) : null}
          {draftCreated ? (
            <p role="status" className="text-sm">
              Borrador creado. Puedes editarlo abajo antes de enviarlo a
              aprobación.
            </p>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
