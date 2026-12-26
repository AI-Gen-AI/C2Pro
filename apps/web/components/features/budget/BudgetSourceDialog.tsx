"use client";

import { useState } from "react";
import Link from "next/link";
import { isAxiosError } from "axios";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { BudgetRole } from "./BudgetForecastView";
import type {
  BudgetSourceErrorResponse,
  BudgetSourceSelection,
  DocumentListItem,
} from "@/lib/api/generated/models";
import {
  listDocumentsForProjectApiV1ProjectsProjectIdDocumentsGet as listDocuments,
  listDocumentRevisionStatusesEndpointApiV1DocumentsDocumentIdRevisionsGet as listRevisions,
} from "@/lib/api/generated/documents/documents";

const DOCUMENTS_PER_PAGE = 100;
const SELECT_CLASS =
  "min-h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm focus-visible:outline-2 focus-visible:outline-ring disabled:opacity-60";

function selectionError(error: unknown): string {
  if (!isAxiosError<BudgetSourceErrorResponse>(error))
    return "No se pudo guardar la fuente. La selección anterior sigue activa.";
  if (error.response?.status === 403)
    return "Tu cuenta no tiene permiso para cambiar las fuentes de presupuesto.";
  if (error.response?.status === 404)
    return "No se encontró la revisión en este proyecto. Vuelve a cargar la lista.";
  const detail = error.response?.data?.detail;
  const location = detail?.locator ? ` Ubicación: ${detail.locator}.` : "";
  switch (detail?.code) {
    case "bc3_parsed_lines_not_available":
      return "Esta revisión BC3 no tiene partidas parseadas disponibles. Reprocésala en Documentos o elige un XLSX.";
    case "unverified_xlsx_cell":
      return `La tabla contiene una fórmula o una celda con error. Guarda el importe como valor y carga una nueva revisión.${location}`;
    case "duplicate_item_code":
      return `Hay un código de partida repetido. Usa códigos únicos y carga otra revisión.${location}`;
    case "missing_currency_header":
    case "missing_or_invalid_currency":
    case "xlsx_currency_conflicts_with_header":
    case "xlsx_currency_conflicts_with_amount":
      return `La moneda no está indicada o no coincide con la del importe. Corrige el XLSX y carga otra revisión.${location}`;
    case "invalid_or_excessively_precise_amount":
      return `Hay un importe ambiguo o con demasiados decimales. Revísalo antes de volver a cargar el XLSX.${location}`;
    default:
      return "No se pudo usar esta revisión. La selección anterior sigue activa.";
  }
}

export function BudgetSourceDialog({
  projectId,
  scope,
  role,
  onClose,
  onSelect,
}: {
  projectId: string;
  scope: readonly (string | null)[];
  role: BudgetRole;
  onClose: () => void;
  onSelect: (selection: BudgetSourceSelection) => Promise<unknown>;
}) {
  const [documentId, setDocumentId] = useState("");
  const [revisionId, setRevisionId] = useState("");
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const documents = useInfiniteQuery({
    queryKey: ["budget-source-documents", ...scope, projectId],
    queryFn: ({ pageParam, signal }) =>
      listDocuments(
        projectId,
        { skip: pageParam, limit: DOCUMENTS_PER_PAGE },
        signal,
      ),
    initialPageParam: 0,
    getNextPageParam: (lastPage) => {
      const next = lastPage.skip + lastPage.items.length;
      return lastPage.items.length > 0 && next < lastPage.total_count
        ? next
        : undefined;
    },
  });
  const fileOptions = new Map<string, DocumentListItem>();
  for (const page of documents.data?.pages ?? []) {
    for (const file of page.items) {
      if (
        file.document_type === "budget" &&
        /\.(xlsx|bc3)$/i.test(file.filename)
      )
        fileOptions.set(file.id, file);
    }
  }
  const revisions = useQuery({
    queryKey: ["budget-source-revisions", ...scope, projectId, documentId],
    queryFn: ({ signal }) => listRevisions(documentId, signal),
    enabled: Boolean(documentId),
  });
  const options = (revisions.data ?? []).filter(
    (revision) => revision.status !== "unavailable",
  );
  const roleLabel =
    role === "contracted" ? "presupuesto contratado" : "previsión";
  const documentHref = `/projects/${encodeURIComponent(projectId)}/documents`;
  const selectable =
    fileOptions.has(documentId) &&
    options.some((item) => item.revision_id === revisionId);
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !saving) onClose();
      }}
    >
      <DialogContent
        className="max-h-[90dvh] overflow-y-auto sm:max-w-lg"
        onEscapeKeyDown={(event) => {
          if (saving) event.preventDefault();
        }}
      >
        <DialogHeader>
          <DialogTitle>Seleccionar {roleLabel}</DialogTitle>
          <DialogDescription>
            Elige un archivo y su revisión exacta. Solo cambia el{" "}
            {role === "contracted" ? "contratado" : "coste previsto"}.
          </DialogDescription>
        </DialogHeader>
        <form
          className="space-y-4"
          onSubmit={async (event) => {
            event.preventDefault();
            if (!selectable || saving) return;
            setSaving(true);
            setFormError(null);
            try {
              await onSelect({
                document_id: documentId,
                revision_id: revisionId,
              });
              onClose();
            } catch (error) {
              setFormError(selectionError(error));
            } finally {
              setSaving(false);
            }
          }}
        >
          <div className="space-y-1.5">
            <label
              htmlFor="budget-source-document"
              className="text-sm font-medium"
            >
              Archivo de presupuesto
            </label>
            <select
              id="budget-source-document"
              className={SELECT_CLASS}
              value={documentId}
              disabled={saving || fileOptions.size === 0}
              onChange={(event) => {
                setDocumentId(event.target.value);
                setRevisionId("");
                setFormError(null);
              }}
            >
              <option value="">
                {documents.isPending
                  ? "Cargando archivos…"
                  : "Elige un archivo"}
              </option>
              {Array.from(fileOptions.values(), (file) => (
                <option key={file.id} value={file.id}>
                  {file.filename}
                </option>
              ))}
            </select>
            {documents.isError ? (
              <div
                className="flex flex-wrap items-center gap-2 text-sm text-destructive"
                role="alert"
              >
                No se cargaron todos los archivos.
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void documents.refetch()}
                >
                  Reintentar archivos
                </Button>
              </div>
            ) : !documents.isPending &&
              fileOptions.size === 0 &&
              !documents.hasNextPage ? (
              <p className="text-sm text-muted-foreground">
                No hay archivos de tipo Presupuesto (.xlsx o .bc3) en el
                proyecto.
              </p>
            ) : null}
            {documents.hasNextPage && (
              <Button
                className="px-0"
                type="button"
                variant="link"
                size="sm"
                disabled={documents.isFetchingNextPage || saving}
                onClick={() => void documents.fetchNextPage()}
              >
                {documents.isFetchingNextPage
                  ? "Cargando más archivos…"
                  : "Cargar más archivos"}
              </Button>
            )}
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="budget-source-revision"
              className="text-sm font-medium"
            >
              Revisión
            </label>
            <select
              id="budget-source-revision"
              className={SELECT_CLASS}
              value={revisionId}
              disabled={saving || !documentId || options.length === 0}
              onChange={(event) => {
                setRevisionId(event.target.value);
                setFormError(null);
              }}
            >
              <option value="">
                {documentId && revisions.isPending
                  ? "Cargando revisiones…"
                  : "Elige una revisión"}
              </option>
              {options.map((revision) => (
                <option key={revision.revision_id} value={revision.revision_id}>
                  {revision.rev_no != null
                    ? `Revisión ${revision.rev_no}`
                    : "Revisión"}{" "}
                  · {revision.revision_id.slice(0, 8)}
                  {revision.is_current ? " (actual)" : ""}
                </option>
              ))}
            </select>
            {documentId && revisions.isError && (
              <div
                className="flex flex-wrap items-center gap-2 text-sm text-destructive"
                role="alert"
              >
                No se pudieron cargar las revisiones.
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void revisions.refetch()}
                >
                  Reintentar revisiones
                </Button>
              </div>
            )}
            {documentId && revisions.isSuccess && options.length === 0 && (
              <p className="text-sm text-muted-foreground">
                Este archivo no tiene revisiones disponibles.
              </p>
            )}
          </div>
          <Button
            asChild
            variant="link"
            className="h-auto px-0 text-primary-text"
          >
            <Link href={documentHref}>
              Abrir Documentos para subir una versión
            </Link>
          </Button>
          {formError && (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 p-3 text-sm text-destructive"
            >
              {formError}
            </p>
          )}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={saving}
              onClick={onClose}
            >
              Cancelar
            </Button>
            <Button type="submit" disabled={!selectable || saving}>
              {saving ? "Guardando…" : "Usar esta revisión"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
