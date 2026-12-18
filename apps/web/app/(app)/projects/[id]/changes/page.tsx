"use client";

import Link from "next/link";
import { useState } from "react";
import { useParams } from "next/navigation";
import { useInfiniteQuery, type InfiniteData } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Clock3, FileSearch, GitCompareArrows, History, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient } from "@/lib/api/client";
import { ChangeQualification } from "./change-qualification";
import { DOCUMENT_TYPE_LABEL, revisionPairLabel, SUMMARY_LABEL, SUMMARY_TYPES, useTimelineDocuments, useTimelineSummary, type ChangeItem } from "./timeline-data";

const UNAVAILABLE = "unavailable";
type Timeline = { items: ChangeItem[]; next_cursor: string | null };

function stateBadge(item: ChangeItem) {
  if (item.state === "processing") return <Badge variant="secondary"><Clock3 className="mr-1 h-3 w-3" />Procesando</Badge>;
  if (item.state === "needs_review") return <Badge variant="warning"><AlertTriangle className="mr-1 h-3 w-3" />Requiere revisión</Badge>;
  if (item.state === "error") return <Badge variant="destructive">Error de análisis</Badge>;
  if (item.change_cause === "NEWLY_DISCOVERED") return <Badge variant="secondary"><Sparkles className="mr-1 h-3 w-3" />Información nueva</Badge>;
  if (item.change_cause === "BUSINESS_STATE_CHANGED") return <Badge variant="secondary"><GitCompareArrows className="mr-1 h-3 w-3" />Hay cambios</Badge>;
  return <Badge variant="outline"><CheckCircle2 className="mr-1 h-3 w-3" />Sin cambios</Badge>;
}

function lineageBadge(item: ChangeItem) {
  if (item.effective === false) return <Badge variant="outline"><History className="mr-1 h-3 w-3" />Histórico: reemplazado</Badge>;
  if (item.derivation === "recomputed") return <Badge variant="secondary">Comparación actualizada</Badge>;
  return null;
}

// An error, a pending review or an unfinished comparison is never "no material change":
// that title is reserved for a completed comparison that found no change cause.
function itemTitle(item: ChangeItem): string {
  if (item.state === "error") return "Falló el análisis de la versión";
  if (item.state === "needs_review") return "El cambio requiere revisión";
  if (item.state === "processing") return "Comparando la nueva versión";
  if (item.change_cause === "NEWLY_DISCOVERED") return "C2Pro encontró información nueva";
  if (item.change_cause === "BUSINESS_STATE_CHANGED") return "El contenido del proyecto cambió";
  return "No se encontraron cambios relevantes";
}

export default function ProjectChangesPage() {
  const { id: projectId } = useParams<{ id: string }>();
  return <TimelineContent key={projectId} projectId={projectId} />;
}

function TimelineContent({ projectId }: { projectId: string }) {
  const [documentFilter, setDocumentFilter] = useState("");
  const timeline = useInfiniteQuery<Timeline, Error, InfiniteData<Timeline, string | null>, [string, string], string | null>({
    queryKey: ["project-timeline", projectId],
    initialPageParam: null,
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
    queryFn: async ({ pageParam, signal }) =>
      (await apiClient.get<Timeline>(`/projects/${projectId}/timeline`, {
        signal,
        params: pageParam ? { cursor: pageParam } : undefined,
      })).data,
    enabled: Boolean(projectId),
    refetchOnMount: "always",
    refetchInterval: (query) => query.state.data?.pages.some((page) => page.items.some((item) => item.state === "processing")) ? 5000 : false,
  });
  const items = [...new Map(timeline.data?.pages.flatMap((page) => page.items.map((item) => [item.event_id, item] as const))).values()];

  const { documents, documentsLoading, revisions } = useTimelineDocuments(projectId, items);
  const knownDocuments = [...new Set(items.map((item) => item.document_id))].flatMap((id) => {
    const doc = id ? documents.get(id) : undefined;
    return doc ? [doc] : [];
  }).sort((a, b) => a.filename.localeCompare(b.filename, "es-ES"));
  const hasUnavailable = items.some((item) => !item.document_id || !documents.has(item.document_id));
  const activeFilter = documentFilter === UNAVAILABLE
    ? hasUnavailable ? UNAVAILABLE : ""
    : knownDocuments.some((doc) => doc.id === documentFilter) ? documentFilter : "";
  const visibleItems = items.filter((item) => !activeFilter || (activeFilter === UNAVAILABLE
    ? !item.document_id || !documents.has(item.document_id)
    : item.document_id === activeFilter));
  const summary = useTimelineSummary(projectId, visibleItems);

  return (
    <div className="space-y-5" data-testid="project-changes-page">
      <div>
        <h1 className="text-3xl font-bold tracking-tight">¿Qué cambió?</h1>
        <p className="mt-1 text-muted-foreground">Registro de cada nueva versión: qué cambió, cuándo y en qué texto se apoya.</p>
      </div>
      {timeline.isPending ? (
        <p role="status" className="py-16 text-center text-muted-foreground">Cargando el historial de cambios…</p>
      ) : timeline.isError && !timeline.data ? (
        <Card><CardContent className="space-y-4 pt-6 text-center">
          <p role="alert" className="text-destructive">No pudimos cargar el historial de cambios de este proyecto.</p>
          <Button variant="outline" disabled={timeline.isFetching} onClick={() => void timeline.refetch()}>Reintentar</Button>
        </CardContent></Card>
      ) : !items.length && !timeline.hasNextPage ? (
        <EmptyState title="Todavía no hay versiones nuevas de ningún documento" body="Sube y analiza un documento y después sube una nueva versión para ver qué cambió y en qué texto se apoya." />
      ) : null}
      {items.length > 0 ? (
        <Card>
          <CardHeader className="gap-4 sm:flex-row sm:items-start sm:justify-between sm:space-y-0">
            <div>
              <h2 className="text-base font-semibold">Resumen del periodo cargado</h2>
              <p className="mt-1 text-sm text-muted-foreground">Cambios en las comparaciones vigentes de los documentos mostrados.</p>
            </div>
            <label className="flex min-w-0 flex-col gap-1 text-sm font-medium sm:max-w-[45%]">
              Documento
              <select
                className="min-h-9 w-full min-w-0 rounded-md border border-input bg-background px-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
                value={activeFilter}
                disabled={documentsLoading}
                onChange={(event) => setDocumentFilter(event.target.value)}
              >
                <option value="">Todos los documentos</option>
                {knownDocuments.map((doc) => <option key={doc.id} value={doc.id}>{doc.filename}</option>)}
                {hasUnavailable && !documentsLoading ? <option value={UNAVAILABLE}>Documentos no disponibles</option> : null}
              </select>
            </label>
          </CardHeader>
          <CardContent className="space-y-3">
            {summary.loading ? <p role="status" className="text-sm text-muted-foreground">Calculando el resumen…</p> : (
              <dl className="grid grid-cols-3 gap-2" aria-label="Cambios por tipo">
                {SUMMARY_TYPES.map((type) => <div key={type} className="min-w-0 rounded-md border px-2 py-2 text-center">
                  <dt className="break-words text-xs text-muted-foreground sm:text-sm">{SUMMARY_LABEL[type]}</dt>
                  <dd className="text-xl font-semibold tabular-nums">{summary.incomplete && !summary.hasResults ? <span className="text-xs font-medium">No disponible</span> : summary.counts[type]}</dd>
                </div>)}
              </dl>
            )}
            {summary.incomplete ? <p className="text-sm text-muted-foreground">Faltan detalles de algunas comparaciones. Los recuentos disponibles pueden estar incompletos.</p> : null}
          </CardContent>
        </Card>
      ) : null}
      <div className="space-y-3">
        {visibleItems.map((item) => {
          const doc = item.document_id ? documents.get(item.document_id) : undefined;
          const version = revisionPairLabel(item, item.document_id ? revisions.get(item.document_id) : undefined);
          const revisionHref = item.document_id && item.provenance?.target_revision_id
            ? `/projects/${projectId}/changes/${item.document_id}/${item.provenance.target_revision_id}`
            : null;
          // A superseded result opens as itself (labelled historical), never as the current one.
          const detailHref = revisionHref && item.effective === false ? `${revisionHref}?event=${item.event_id}` : revisionHref;
          return (
            <Card key={item.event_id} data-testid={`change-item-${item.event_id}`}>
              <CardHeader className="gap-3 sm:flex-row sm:items-start sm:justify-between sm:space-y-0">
                <div className="min-w-0">
                  <h2 className="break-words text-base font-semibold">{doc?.filename || "Documento no disponible"}</h2>
                  <p className="mt-1 text-sm text-muted-foreground">{(doc?.document_type && DOCUMENT_TYPE_LABEL[doc.document_type]) || "Tipo no disponible"} · {version}</p>
                  <p className="mt-1 text-sm">{itemTitle(item)}</p>
                  <time className="mt-1 block text-sm text-muted-foreground" dateTime={item.occurred_at}>{new Date(item.occurred_at).toLocaleString("es-ES")}</time>
                </div>
                <div className="flex flex-wrap gap-2">{lineageBadge(item)}<ChangeQualification status={item.matcher_status} />{stateBadge(item)}</div>
              </CardHeader>
              <CardContent className="flex flex-wrap items-center justify-between gap-3">
                <span className="text-sm text-muted-foreground">{item.confidence == null ? "Confianza no disponible" : `${Math.round(item.confidence * 100)}% de confianza`}</span>
                {detailHref ? <Link className="text-sm font-medium text-primary hover:underline" href={detailHref}><FileSearch className="mr-1 inline h-4 w-4" />Ver antes, después y alertas</Link> : null}
              </CardContent>
            </Card>
          );
        })}
      </div>
      {timeline.hasNextPage ? (
        <div className="space-y-2 text-center">
          {timeline.isFetchNextPageError ? <p role="alert" className="text-sm text-destructive">No pudimos cargar más cambios. Puedes volver a intentarlo.</p> : null}
          <Button variant="outline" disabled={timeline.isFetching} onClick={() => void timeline.fetchNextPage()}>
            {timeline.isFetchingNextPage ? "Cargando más cambios…" : "Cargar más"}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

function EmptyState({ title, body }: { title: string; body: string }) {
  return <Card className="mx-auto mt-12 max-w-2xl text-center"><CardHeader><CardTitle>{title}</CardTitle></CardHeader><CardContent className="text-muted-foreground">{body}</CardContent></Card>;
}
