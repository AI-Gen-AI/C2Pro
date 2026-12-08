"use client";

import { useState } from "react";
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useGetDocumentEntitiesEndpointApiV1DocumentsDocumentIdEntitiesGet,
  useListDocumentRevisionStatusesEndpointApiV1DocumentsDocumentIdRevisionsGet,
} from "@/lib/api/generated/documents/documents";
import type { RevisionStatus } from "@/lib/api/generated/models";

type SelectedRevision = { documentId: string; revisionId: string };

// A current revision is only authoritative when the trusted-current resolver
// explicitly establishes its basis, not from a stale is_current flag alone.
function isTrustedCurrent(revision: RevisionStatus): boolean {
  return (
    revision.status === "available" &&
    revision.trust_state === "trusted" &&
    revision.is_current === true &&
    revision.current_basis === "trusted"
  );
}

function revisionLabel(revision: RevisionStatus): string {
  if (revision.status !== "available") return "Estado no disponible";
  if (isTrustedCurrent(revision)) return "Versión vigente de confianza";
  if (revision.trust_state === "proposed") return "Propuesta — sin confianza";
  if (revision.trust_state === "trusted" && revision.is_current) {
    return "Versión de confianza — vigencia sin resolver";
  }
  if (revision.trust_state === "trusted") {
    return "Versión de confianza — no vigente";
  }
  if (revision.trust_state === "rejected") return "Rechazada — histórica";
  if (revision.trust_state === "superseded") return "Sustituida — histórica";
  return "Confianza de la versión no establecida";
}

/**
 * PQ-HITL-03: an explicitly revision-scoped *read-only* inspection surface.
 * IMPORTANT: these preview rows must never feed the authoritative graph,
 * entity-approval controls, current Health/Coherence, alert counts or exports.
 */
export function EvidenceRevisionHistoryPanel({
  documentId,
  projectId,
}: {
  documentId: string | null;
  projectId?: string;
}) {
  const [selection, setSelection] = useState<SelectedRevision | null>(null);
  const revisionsQuery =
    useListDocumentRevisionStatusesEndpointApiV1DocumentsDocumentIdRevisionsGet(
      documentId ?? "",
      { query: { enabled: Boolean(documentId) } },
    );
  const revisions = revisionsQuery.data ?? [];
  const selectedRevisionId =
    selection?.documentId === documentId &&
    revisions.some((revision) => revision.revision_id === selection.revisionId)
      ? selection.revisionId
      : null;
  const selectedRevision = revisions.find(
    (revision) => revision.revision_id === selectedRevisionId,
  );
  const clausesQuery =
    useGetDocumentEntitiesEndpointApiV1DocumentsDocumentIdEntitiesGet(
      documentId ?? "",
      { revision_id: selectedRevisionId },
      { query: { enabled: Boolean(documentId && selectedRevisionId) } },
    );
  const clauses = (clausesQuery.data ?? []).filter(
    (entity) => entity.type === "clause",
  );
  const trustedCurrentRevision = revisions.find(isTrustedCurrent);
  const comparingProposal = selectedRevision?.trust_state === "proposed" &&
    Boolean(trustedCurrentRevision && trustedCurrentRevision.revision_id !== selectedRevisionId);
  const baselineRevisionId = comparingProposal ? trustedCurrentRevision?.revision_id ?? null : null;
  // Read the approved A independently from the proposed B. This is a
  // revision-scoped extracted-entity preview (a title can replace raw clause
  // text), not a verified source quote, semantic diff or approval.
  const baselineClausesQuery =
    useGetDocumentEntitiesEndpointApiV1DocumentsDocumentIdEntitiesGet(
      documentId ?? "",
      { revision_id: baselineRevisionId },
      { query: { enabled: Boolean(documentId && baselineRevisionId) } },
    );
  const baselineClauses = (baselineClausesQuery.data ?? []).filter(
    (entity) => entity.type === "clause",
  );
  const hasTrustedCurrent = Boolean(trustedCurrentRevision);

  if (!documentId) return null;

  return (
    <Card data-testid="revision-history-readonly" className="border-border/80">
      <CardHeader>
        <CardTitle>Evidencia por versión del documento</CardTitle>
        <p className="text-sm text-muted-foreground">
          Vista de solo lectura de versiones históricas o propuestas: nunca cambia
          la evidencia vigente, el grafo, la salud, la coherencia ni las alertas activas.
        </p>
      </CardHeader>
      <CardContent className="space-y-3">
        {revisionsQuery.isLoading ? (
          <p className="text-sm">Cargando el historial de versiones…</p>
        ) : revisionsQuery.isError ? (
          <p role="alert" className="text-sm text-destructive">
            No se pudo cargar el historial de versiones. No hay ninguna conclusión sobre la extracción.
          </p>
        ) : revisions.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            Este documento no tiene historial de versiones. Eso no significa que
            no se hayan extraído cláusulas.
          </p>
        ) : (
          <>
            {!hasTrustedCurrent ? (
              <p className="text-sm text-muted-foreground">
                No hay una versión vigente de confianza en esta vista. Pueden existir
                cláusulas históricas o propuestas guardadas.
              </p>
            ) : null}
            <div className="flex flex-wrap gap-2">
              {revisions.map((revision) => (
                <Button
                  key={revision.revision_id}
                  type="button"
                  size="sm"
                  variant={
                    selectedRevisionId === revision.revision_id
                      ? "default"
                      : "outline"
                  }
                  aria-pressed={selectedRevisionId === revision.revision_id}
                  onClick={() =>
                    setSelection({
                      documentId,
                      revisionId: revision.revision_id,
                    })
                  }
                >
                  Versión {revision.rev_no ?? "desconocida"} — {revisionLabel(revision)}
                </Button>
              ))}
            </div>
            {selectedRevision?.trust_state === "proposed" ? (
              <div data-testid="revision-proposal-warning" className="rounded-md border border-amber-500/30 p-3 text-sm">
                La versión {selectedRevision.rev_no ?? "desconocida"} es una propuesta y no está autorizada para la salud, la coherencia, las alertas ni las exportaciones vigentes.
                {trustedCurrentRevision ? (
                  <span> La versión aprobada {trustedCurrentRevision.rev_no ?? "desconocida"} sigue siendo la vigente de confianza.</span>
                ) : (
                  <span> No se puede verificar ninguna versión vigente de confianza; no se asume ninguna base aprobada.</span>
                )}
              </div>
            ) : null}
            {selectedRevision ? (
              <div
                data-testid="revision-specific-preview"
                className="rounded-md border border-border/70 p-3"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline">{revisionLabel(selectedRevision)}</Badge>
                  <span className="text-xs text-muted-foreground">
                    Identificador de versión: <code>{selectedRevision.revision_id}</code>
                  </span>
                </div>
                {comparingProposal && trustedCurrentRevision ? (
                  <div data-testid="revision-a-b-comparison" className="mt-3 space-y-2 rounded-md border p-3">
                    <p className="font-medium">Aprobada (A) frente a propuesta (B): vista previa de cláusulas extraídas</p>
                    <p className="text-xs text-muted-foreground">
                      Etiquetas de cláusulas extraídas, solo lectura; no son una verificación del texto original ni una comparación de cambios calculada. Solo una decisión humana aprobada puede cambiar la versión vigente de confianza.
                    </p>
                    <div className="grid gap-3 md:grid-cols-2">
                      <div data-testid="revision-approved-baseline" className="rounded border p-2">
                        <p className="mb-2 font-medium">Versión aprobada {trustedCurrentRevision.rev_no ?? "desconocida"} (A)</p>
                        {baselineClausesQuery.isLoading ? <p>Cargando la evidencia aprobada…</p>
                          : baselineClausesQuery.isError ? <p role="alert">La evidencia de la versión aprobada no está disponible.</p>
                          : <>
                            <p>{baselineClauses.length} cláusulas extraídas guardadas</p>
                            <ul className="mt-2 space-y-1">
                              {baselineClauses.slice(0, 3).map((clause) => (
                                <li key={clause.id} className="whitespace-pre-wrap rounded bg-muted/40 p-2">{clause.text}</li>
                              ))}
                            </ul>
                          </>}
                      </div>
                      <div data-testid="revision-proposed-source" className="rounded border p-2">
                        <p className="mb-2 font-medium">Versión propuesta {selectedRevision.rev_no ?? "desconocida"} (B)</p>
                        {clausesQuery.isLoading ? <p>Cargando la evidencia propuesta…</p>
                          : clausesQuery.isError ? <p role="alert">La evidencia de la versión propuesta no está disponible.</p>
                          : <>
                            <p>{clauses.length} cláusulas extraídas guardadas</p>
                            <ul className="mt-2 space-y-1">
                              {clauses.slice(0, 3).map((clause) => (
                                <li key={clause.id} className="whitespace-pre-wrap rounded bg-muted/40 p-2">{clause.text}</li>
                              ))}
                            </ul>
                          </>}
                      </div>
                    </div>
                    {projectId ? (
                      <Link className="inline-block text-sm font-medium text-primary underline-offset-4 hover:underline"
                        href={`/projects/${encodeURIComponent(projectId)}/changes`}>
                        Ver las comparaciones registradas en Qué ha cambiado
                      </Link>
                    ) : null}
                  </div>
                ) : null}
                {clausesQuery.isLoading ? (
                  <p className="mt-2 text-sm">Cargando las cláusulas de esta versión…</p>
                ) : clausesQuery.isError ? (
                  <p role="alert" className="mt-2 text-sm text-destructive">
                    La evidencia de esta versión no está disponible. No se puede
                    deducir que no se extrajo nada.
                  </p>
                ) : (
                  <>
                    <p className="mt-2 text-sm">
                      {clauses.length} cláusulas guardadas en la versión seleccionada
                    </p>
                    {clauses.length === 0 ? (
                      <p className="mt-2 text-xs text-muted-foreground">
                        Esta versión no devolvió cláusulas. Eso no dice nada sobre
                        ninguna otra versión.
                      </p>
                    ) : (
                      <ul className="mt-2 max-h-72 space-y-2 overflow-y-auto text-sm">
                        {clauses.map((clause) => (
                          <li key={clause.id} className="rounded bg-muted/40 p-2">
                            {clause.text}
                          </li>
                        ))}
                      </ul>
                    )}
                  </>
                )}
              </div>
            ) : null}
          </>
        )}
      </CardContent>
    </Card>
  );
}
