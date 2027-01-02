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
import { previewInitialWbsApiV1ProjectsProjectIdWbsProposalsPreviewPost as previewProposal } from "@/lib/api/generated/wbs-proposals/wbs-proposals";
import type {
  WBSImportResponse,
  WBSProposalPreviewResponse,
} from "@/lib/api/generated/models";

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
        workPackage: row.control_level === "work_package",
        parent:
          typeof row.parent_source_ref === "string"
            ? row.parent_source_ref
            : null,
      },
    ];
  });
}

function placementSummary(
  value: string | undefined,
  rows: ReturnType<typeof snapshotRows>,
) {
  if (!value) return null;
  if (value === "root") return "Ubicación: primer nivel";
  const row = rows.find((entry) => `row:${entry.ref}` === value);
  return row
    ? `Ubicación: bajo ${row.code} · ${row.name} (${describeSourceRef(row.ref) ?? row.ref})`
    : null;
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
  const [busy, setBusy] = useState<"parse" | "proposal" | "draft" | null>(null);
  const [combine, setCombine] = useState(false);
  const [profile, setProfile] = useState<"" | "epc" | "software">("");
  const [proposal, setProposal] = useState<WBSProposalPreviewResponse | null>(
    null,
  );
  const [placements, setPlacements] = useState<Record<string, string>>({});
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
    setCombine(false);
    setProfile("");
    setProposal(null);
    setPlacements({});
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

  async function reviewProposal() {
    if (
      !canCreate ||
      !profile ||
      disabled ||
      inFlight.current ||
      draftAttempted
    )
      return;
    const operation = start();
    setBusy("proposal");
    setProposal(null);
    setPlacements({});
    setError(null);
    try {
      const result = await previewProposal(
        projectId,
        { provider: "deterministic", profile },
        operation.signal,
      );
      if (!operation.current()) return;
      if (
        result.proposal.provider !== "deterministic" ||
        result.proposal.profile !== profile
      ) {
        throw new Error(
          "Preview does not match the chosen deterministic profile",
        );
      }
      setProposal(result);
    } catch (cause) {
      if (!operation.current()) return;
      const code = (
        cause as { response?: { data?: { error_code?: unknown } } } | null
      )?.response?.data?.error_code;
      setError(
        code === "WBS_PROPOSAL_AMBIGUOUS_SOURCE"
          ? "Hay más de una fuente aprobada para el mismo uso. No se incluyó ninguna mejora."
          : "No se pudieron proponer mejoras con el cronograma base y el presupuesto contratado aprobados. No se creó un borrador.",
      );
    } finally {
      operation.finish();
    }
  }

  const selected = Object.entries(placements).filter(([, location]) =>
    Boolean(location),
  );

  async function createDraft() {
    if (
      !result ||
      !canCreate ||
      disabled ||
      inFlight.current ||
      draftAttempted ||
      !title.trim() ||
      (combine && (!proposal || !profile || !selected.length))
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
        {
          title: title.trim(),
          ...(combine && proposal && profile
            ? {
                combination: {
                  profile,
                  expected_import_digest: result.snapshot_digest,
                  expected_proposal_digest: proposal.digest,
                  placements: selected.map(([ref, location]) => ({
                    proposal_ref: ref,
                    parent_import_ref:
                      location === "root" ? null : location.slice(4),
                  })),
                },
              }
            : {}),
        },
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
      if (
        code === "WBS_COMBINATION_STALE_PROPOSAL" ||
        code === "WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED" ||
        code === "WBS_PROPOSAL_AMBIGUOUS_SOURCE" ||
        code === "WBS_COMBINATION_DEPTH_LIMIT" ||
        code === "WBS_COMBINATION_INVALID_PLACEMENT"
      ) {
        // These validations precede creating any draft. An uncertain transport result is handled below.
        setDraftAttempted(false);
        setProposal(null);
        setPlacements({});
        setError(
          "Las fuentes o la ubicación ya no admiten esta selección. Revisa de nuevo las mejoras; no se creó un borrador.",
        );
        return;
      }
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
          {busy === "parse"
            ? "Leyendo la WBS…"
            : busy === "proposal"
              ? "Buscando mejoras…"
              : "Creando el borrador…"}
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
            <div className="space-y-3">
              <Button
                type="button"
                variant="outline"
                disabled={disabled || busy !== null}
                aria-expanded={combine}
                aria-controls="wbs-combination"
                onClick={() => {
                  setCombine(!combine);
                  setProposal(null);
                  setPlacements({});
                  setError(null);
                }}
              >
                {combine
                  ? "Volver a solo importar"
                  : "Combinar con mejoras de fuentes aprobadas"}
              </Button>
              {combine ? (
                <div
                  id="wbs-combination"
                  className="space-y-3 rounded border p-3"
                >
                  <p className="text-sm">
                    El árbol importado se conserva. Elige dónde incorporar cada
                    mejora antes de crear un solo borrador. Ninguna se
                    selecciona por defecto.
                  </p>
                  <div className="flex flex-wrap items-end gap-2">
                    <div>
                      <Label htmlFor="wbs-combination-profile">
                        Tipo de proyecto para comparar
                      </Label>
                      <select
                        className="block rounded border bg-background p-2 text-sm"
                        id="wbs-combination-profile"
                        disabled={disabled || busy !== null}
                        value={profile}
                        onChange={(event) => {
                          const value = event.target.value;
                          setProfile(
                            value === "epc" || value === "software"
                              ? value
                              : "",
                          );
                          setProposal(null);
                          setPlacements({});
                          setError(null);
                        }}
                      >
                        <option value="">Selecciona un tipo</option>
                        <option value="epc">EPC</option>
                        <option value="software">Software</option>
                      </select>
                    </div>
                    <Button
                      type="button"
                      variant="outline"
                      disabled={disabled || busy !== null || !profile}
                      onClick={() => void reviewProposal()}
                    >
                      Comparar mejoras
                    </Button>
                  </div>
                  {proposal ? (
                    <ul
                      aria-label="Mejoras de fuentes aprobadas"
                      className="space-y-2"
                    >
                      {proposal.proposal.nodes
                        .filter((node) => node.work_package)
                        .map((node, index) => (
                          <li
                            key={node.ref}
                            className="space-y-1 rounded border p-2 text-sm"
                          >
                            <p className="font-medium break-words">
                              {node.name}
                            </p>
                            <p className="text-muted-foreground">
                              {node.rationale}
                            </p>
                            <ul className="text-muted-foreground">
                              {node.origins.map((origin) => (
                                <li
                                  key={`${origin.family}:${origin.revision_id}:${origin.locator}`}
                                >
                                  {origin.family === "budget"
                                    ? "Presupuesto aprobado"
                                    : "Cronograma aprobado"}
                                  : {origin.locator}
                                </li>
                              ))}
                            </ul>
                            <Label htmlFor={`wbs-combine-placement-${index}`}>
                              Ubicación de la mejora {index + 1}
                            </Label>
                            <select
                              id={`wbs-combine-placement-${index}`}
                              value={placements[node.ref] ?? ""}
                              disabled={disabled || busy !== null}
                              aria-describedby={`wbs-combine-location-${index}`}
                              className="block max-w-full rounded border bg-background p-2"
                              onChange={(event) => {
                                const location = event.target.value;
                                setPlacements((values) => ({
                                  ...values,
                                  [node.ref]: location,
                                }));
                              }}
                            >
                              <option value="">No incorporar</option>
                              <option value="root">
                                Como nodo de primer nivel
                              </option>
                              {rows
                                .filter((row) => !row.workPackage)
                                .map((row) => (
                                  <option
                                    key={row.ref}
                                    value={`row:${row.ref}`}
                                  >
                                    Bajo {row.code} · {row.name} (
                                    {describeSourceRef(row.ref) ?? row.ref})
                                  </option>
                                ))}
                            </select>
                            <p
                              id={`wbs-combine-location-${index}`}
                              className="sm:hidden break-words text-xs text-muted-foreground"
                              aria-live="polite"
                            >
                              {placementSummary(placements[node.ref], rows)}
                            </p>
                          </li>
                        ))}
                    </ul>
                  ) : null}
                </div>
              ) : null}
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
                  disabled={
                    disabled ||
                    busy !== null ||
                    !title.trim() ||
                    (combine && (!proposal || !selected.length))
                  }
                >
                  {combine
                    ? "Crear un borrador combinado"
                    : "Crear borrador editable"}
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
