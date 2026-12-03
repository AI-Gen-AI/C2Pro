"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Clock3, FileSearch, GitCompareArrows, History, Sparkles } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient } from "@/lib/api/client";

type ChangeItem = {
  event_id: string;
  occurred_at: string;
  event_type: string;
  state: "processing" | "ready" | "needs_review" | "error";
  change_cause: "BUSINESS_STATE_CHANGED" | "NEWLY_DISCOVERED" | null;
  confidence: number | null;
  document_id: string | null;
  provenance: { target_revision_id?: string; diff_engine_version?: string };
  // Read-time qualification: an older or unregistered matcher is never settled intelligence.
  matcher_status?: "current" | "legacy" | "unsupported" | null;
  legacy_matcher?: boolean;
  qualification_reason?: string | null;
  // Lineage (C3b-2): which result of a revision is effective is decided by lineage
  // and matcher qualification, never by recency alone; superseded results stay visible.
  derivation?: "original" | "recomputed" | "reinterpreted" | null;
  derived_from_event_id?: string | null;
  effective?: boolean | null;
  superseded_by_event_id?: string | null;
};

type Timeline = { items: ChangeItem[]; next_cursor: string | null };

function stateBadge(item: ChangeItem) {
  if (item.state === "processing") return <Badge variant="secondary"><Clock3 className="mr-1 h-3 w-3" />Procesando</Badge>;
  if (item.state === "needs_review") return <Badge variant="warning"><AlertTriangle className="mr-1 h-3 w-3" />Requiere revisión</Badge>;
  if (item.state === "error") return <Badge variant="destructive">Error de análisis</Badge>;
  if (item.change_cause === "NEWLY_DISCOVERED") return <Badge variant="secondary"><Sparkles className="mr-1 h-3 w-3" />Información nueva</Badge>;
  if (item.change_cause === "BUSINESS_STATE_CHANGED") return <Badge variant="success"><GitCompareArrows className="mr-1 h-3 w-3" />Hay cambios</Badge>;
  return <Badge variant="outline"><CheckCircle2 className="mr-1 h-3 w-3" />Sin cambios</Badge>;
}

function matcherBadge(item: ChangeItem) {
  if (item.matcher_status === "legacy") return <Badge variant="outline">Comparador anterior</Badge>;
  if (item.matcher_status === "unsupported") return <Badge variant="outline">Comparador sin verificar</Badge>;
  return null;
}

function lineageBadge(item: ChangeItem) {
  if (item.effective === false) return <Badge variant="outline"><History className="mr-1 h-3 w-3" />Histórico: reemplazado</Badge>;
  if (item.derivation === "recomputed") return <Badge variant="secondary">Recalculado con el comparador actual</Badge>;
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
  const { data, isLoading, error } = useQuery({
    queryKey: ["project-timeline", projectId],
    queryFn: async () => (await apiClient.get<Timeline>(`/projects/${projectId}/timeline`)).data,
    enabled: Boolean(projectId),
    refetchOnMount: "always",
    refetchInterval: (query) => query.state.data?.items.some((item) => item.state === "processing") ? 5000 : false,
  });

  if (isLoading) return <div className="py-24 text-center text-muted-foreground">Cargando el historial de cambios…</div>;
  if (error) return <div className="py-24 text-center text-destructive">No pudimos cargar el historial de cambios de este proyecto.</div>;
  if (!data?.items.length) {
    return <EmptyState title="Todavía no hay historial" body="Sube y analiza un documento y, después, sube una nueva versión para ver aquí qué cambió, con su evidencia." />;
  }

  return (
    <div className="space-y-5" data-testid="project-changes-page">
      <div>
        <h1 className="text-3xl font-bold tracking-tight">¿Qué cambió?</h1>
        <p className="mt-1 text-muted-foreground">Registro de cada nueva versión: qué cambió, cuándo y en qué texto se apoya.</p>
      </div>
      <div className="space-y-3">
        {data.items.map((item) => {
          const revisionHref = item.document_id && item.provenance.target_revision_id
            ? `/projects/${projectId}/changes/${item.document_id}/${item.provenance.target_revision_id}`
            : null;
          // A superseded result opens as itself (labelled historical), never as the current one.
          const detailHref = revisionHref && item.effective === false ? `${revisionHref}?event=${item.event_id}` : revisionHref;
          return (
            <Card key={item.event_id} data-testid={`change-item-${item.event_id}`}>
              <CardHeader className="gap-3 sm:flex-row sm:items-start sm:justify-between">
                <div>
                  <CardTitle className="text-base">{itemTitle(item)}</CardTitle>
                  <p className="mt-1 text-sm text-muted-foreground">{new Date(item.occurred_at).toLocaleString("es-ES")}</p>
                </div>
                <div className="flex flex-wrap gap-2">{lineageBadge(item)}{matcherBadge(item)}{stateBadge(item)}</div>
              </CardHeader>
              <CardContent className="flex flex-wrap items-center justify-between gap-3">
                {item.qualification_reason ? <p className="w-full text-sm text-muted-foreground">{item.matcher_status === "unsupported" ? "Se comparó con un motor no registrado: no es un resultado verificado." : "Se comparó con un comparador anterior: conviene revisar el resultado."}</p> : null}
                <span className="text-sm text-muted-foreground">{item.confidence == null ? "Confianza no disponible" : `${Math.round(item.confidence * 100)}% de confianza`}</span>
                {detailHref ? <Link className="text-sm font-medium text-primary hover:underline" href={detailHref}><FileSearch className="mr-1 inline h-4 w-4" />Ver antes, después y alertas</Link> : null}
              </CardContent>
            </Card>
          );
        })}
      </div>
    </div>
  );
}

function EmptyState({ title, body }: { title: string; body: string }) {
  return <Card className="mx-auto mt-12 max-w-2xl text-center"><CardHeader><CardTitle>{title}</CardTitle></CardHeader><CardContent className="text-muted-foreground">{body}</CardContent></Card>;
}
