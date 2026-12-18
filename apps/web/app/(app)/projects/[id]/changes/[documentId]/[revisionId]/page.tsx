"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, BellRing, FileSearch, History, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { apiClient } from "@/lib/api/client";
import { ChangeQualification } from "../../change-qualification";

type ClauseSnapshot = { full_text?: string; extracted_entities?: { evidence_location?: { page_number?: number | null; page_numbers?: number[] } } } & Record<string, unknown>;
type EvidenceRef = { locator?: string; source?: string };
type Change = { anchor?: string; evidence_refs?: EvidenceRef[]; change_type?: "added" | "removed" | "modified" | "renumbered"; needs_review?: boolean; before?: ClauseSnapshot | null; after?: ClauseSnapshot | null };
type ImpactItem = { target: { entity_type: string; potentially_stale?: boolean | null }; status: "CONFIRMED" | "CANDIDATE" };
type ChangeImpact = { change_index: number; assessment: { status: "CONFIRMED" | "CANDIDATE" | "UNKNOWN"; items: ImpactItem[] } };
type Projection = { status: "none" | "provisional" | "unavailable"; projected_score?: number | null; projected_delta?: number | null; qualification?: string | null };
type Lineage = { matcher_status?: string | null; event_id?: string; occurred_at?: string; event_type?: string; state?: string; derivation?: "original" | "recomputed" | "reinterpreted" | null; effective?: boolean | null; superseded_by_event_id?: string | null };
type AlertChange = { alert_id: string; title: string; outcome: "kept" | "resolved" | "reopened" | "dismissed_kept"; reason: string };
type AlertReconciliation = { created?: number; changes?: AlertChange[] };
type Materialization = { state: string; qualifications: string[]; alert_reconciliation?: AlertReconciliation | null };
type RevisionStatus = { status: "available" | "unavailable"; trust_state?: "proposed" | "trusted" | "rejected" | "superseded" | null; is_current: boolean; current_basis?: "trusted" | "single_revision" | "unresolved" | null; materialization?: Materialization | null };
type Detail = Lineage & { changes: Change[]; evidence_refs?: EvidenceRef[]; state: string; change_cause: string | null; confidence: number | null; qualification_reason?: string | null; impacts?: ChangeImpact[]; projection?: Projection | null; history?: Lineage[]; revision_status?: RevisionStatus | null };

const CAUSE_LABEL: Record<string, string> = { BUSINESS_STATE_CHANGED: "Hay cambios en el contenido", NEWLY_DISCOVERED: "Información nueva" };
const TYPE_LABEL = { added: "Cláusula añadida", removed: "Cláusula eliminada", modified: "Cláusula modificada", renumbered: "Cláusula renumerada" } as const;

function pageLabel(change: Pick<Change, "before" | "after">): string | null {
  const pages = (side: ClauseSnapshot | null | undefined): number[] => {
    const where = side?.extracted_entities?.evidence_location;
    if (where?.page_numbers?.length) return where.page_numbers;
    return typeof where?.page_number === "number" ? [where.page_number] : [];
  };
  const text = (list: number[]) => (list.length > 1 ? `${list[0]}–${list[list.length - 1]}` : String(list[0]));
  const before = pages(change.before);
  const after = pages(change.after);
  if (!before.length && !after.length) return null;
  if (before.length && after.length && text(before) !== text(after)) return `Página ${text(before)} → ${text(after)}`;
  return `Página ${text(after.length ? after : before)}`;
}

export default function ChangeDetailPage() {
  const { id: projectId, documentId, revisionId } = useParams<{ id: string; documentId: string; revisionId: string }>();
  // ?event=<id> reads one specific (possibly historical) comparison of this revision.
  const eventId = useSearchParams()?.get("event") ?? null;
  const base = `/projects/${projectId}/changes/${documentId}/${revisionId}`;
  const { data, isPending, isError, isFetching, refetch } = useQuery({
    queryKey: ["revision-change", projectId, documentId, revisionId, eventId],
    // Approving the revision changes this detail (trust, alert changes): never serve a cached copy.
    staleTime: 0,
    refetchOnMount: "always",
    queryFn: async () => (await apiClient.get<Detail>(`/projects/${projectId}/documents/${documentId}/changes/${revisionId}`, eventId ? { params: { event_id: eventId } } : undefined)).data,
  });
  const heading = (
    <>
      <Link className="inline-flex items-center text-sm text-muted-foreground hover:text-foreground" href={`/projects/${projectId}/changes`}><ArrowLeft aria-hidden="true" className="mr-1 h-4 w-4" />Volver a ¿Qué cambió?</Link>
      <h1 className="text-3xl font-bold tracking-tight">Detalle del cambio</h1>
    </>
  );
  if (isPending || !data) return <div className="space-y-5" data-testid="change-detail-page">
    {heading}
    {isError ? <Card><CardContent className="space-y-4 pt-6 text-center">
      <p role="alert" className="text-destructive">No está disponible el detalle de este cambio.</p>
      <Button variant="outline" disabled={isFetching} onClick={() => void refetch()}>Reintentar</Button>
    </CardContent></Card> : <p role="status" className="py-16 text-center text-muted-foreground">Cargando la evidencia…</p>}
  </div>;
  const stateLabel = data.state === "needs_review" ? "El cambio requiere revisión" :
    data.state === "error" ? "Falló el análisis de la versión" :
    data.state === "processing" ? "Comparando la nueva versión" : "Sin cambios relevantes";
  return <div className="space-y-5" data-testid="change-detail-page">
    {heading}
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">{data.state === "needs_review" ? <ReviewBadge testId="change-detail-state" /> : null}<ChangeQualification status={data.matcher_status} testId="change-detail-qualification" /></div>
      <p className="text-muted-foreground">{(data.change_cause && CAUSE_LABEL[data.change_cause]) || stateLabel} · {data.confidence == null ? "confianza no disponible" : `${Math.round(data.confidence * 100)}% de confianza`}</p>
    </div>
    <LineageNote detail={data} currentHref={base} />
    <RevisionStatusCard status={data.revision_status} />
    <AlertChangesCard status={data.revision_status} />
    <ProjectionNote projection={data.projection} />
    {data.changes.length === 0 ? <Card><CardContent className="pt-6 text-muted-foreground">{data.state === "ready" && !data.change_cause ? "La comparación terminó sin diferencias relevantes." : "No hay diferencias detalladas disponibles."}</CardContent></Card> : data.changes.map((change, index) => {
      const page = pageLabel(change);
      return <Card key={`${change.anchor ?? "change"}-${index}`} data-testid={`change-${index}`}><CardHeader><CardTitle className="flex flex-wrap items-center gap-2 text-base">{change.anchor ? `Cláusula ${change.anchor}` : "Cambio de versión"}{change.change_type ? <Badge variant="secondary" data-testid={`change-type-${index}`}>{TYPE_LABEL[change.change_type]}</Badge> : null}{page ? <span className="text-sm font-normal text-muted-foreground" data-testid={`change-page-${index}`}>{page}</span> : null}</CardTitle>{change.needs_review ? <div className="space-y-1"><ReviewBadge /><p className="text-sm text-muted-foreground">No está claro qué cláusula de la versión anterior corresponde a esta; confírmalo antes de fiarte del cambio.</p></div> : null}</CardHeader><CardContent className="grid gap-4 md:grid-cols-2"><EvidenceComparison change={change} /><ImpactPanel index={index} impact={data.impacts?.find((entry) => entry.change_index === index)} /><div className="md:col-span-2 text-sm text-muted-foreground"><FileSearch className="mr-1 inline h-4 w-4" />{(change.evidence_refs ?? data.evidence_refs ?? []).map((ref) => `${ref.source ?? "origen"}: ${ref.locator ?? "ubicación"}`).join(" · ") || "Evidencia de origen no disponible"}</div></CardContent></Card>;
    })}
    <OutcomeHistory history={data.history} shown={data.event_id} base={base} />
  </div>;
}

// A superseded comparison stays inspectable but is never presented as the current result.
function LineageNote({ detail, currentHref }: { detail: Detail; currentHref: string }) {
  if (detail.effective === false) {
    // A failed newer analysis leaves no current comparison: say so instead of linking back here.
    const failed = detail.history?.find((entry) => entry.event_id === detail.superseded_by_event_id)?.event_type === "revision.analysis_failed";
    return <Card data-testid="change-detail-historical"><CardContent className="flex flex-wrap items-center gap-2 pt-6 text-sm">
      <Badge variant="outline"><History className="mr-1 h-3 w-3" />Histórico: reemplazado</Badge>
      {failed
        ? <span className="text-muted-foreground">Un análisis posterior de esta versión falló, así que no hay comparación vigente; esta se conserva solo como historial.</span>
        : <><span className="text-muted-foreground">Un resultado más reciente reemplaza esta comparación; se conserva solo como historial.</span>
          <Link className="font-medium text-primary hover:underline" href={currentHref}>Ver el resultado vigente</Link></>}
    </CardContent></Card>;
  }
  if (detail.derivation === "recomputed") {
    return <Card data-testid="change-detail-recomputed"><CardContent className="flex flex-wrap items-center gap-2 pt-6 text-sm">
      <Badge variant="secondary">Comparación actualizada</Badge>
      <span className="text-muted-foreground">Se volvió a hacer la comparación con el método actual y las mismas evidencias. El resultado anterior se conserva en el historial.</span>
    </CardContent></Card>;
  }
  return null;
}

const TRUST_LABEL = {
  trusted: "Aprobada",
  proposed: "Pendiente de aprobación: sigue vigente la versión aprobada anterior",
  rejected: "Rechazada: se conserva como historial",
  superseded: "Reemplazada: se conserva como historial",
} as const;

const MATERIALIZATION_LABEL: Record<string, string> = {
  materialized: "Se aplicaron todos los efectos autorizados.",
  pending: "Aprobada: se están aplicando los efectos autorizados.",
  operator_required: "Aprobada: aplicar sus efectos requiere atención del equipo.",
  obsolete: "No se aplicó: otra versión aprobada la reemplazó antes.",
};

const QUALIFICATION_LABEL: Record<string, string> = {
  WBS_GOVERNANCE_REQUIRED: "La propuesta de desglose del trabajo está pendiente de revisión; no forma parte del desglose oficial.",
  RISK_ALERT_RECONCILIATION_REQUIRED: "Las alertas de riesgo de esta versión no se compararon con las de la anterior.",
};

// Trust, currency and materialization come from their own authorities; this card only reports them.
function RevisionStatusCard({ status }: { status: RevisionStatus | null | undefined }) {
  if (!status) return null;
  if (status.status === "unavailable") {
    return <Card data-testid="revision-status"><CardContent className="pt-6 text-sm text-muted-foreground">Estado de la versión no disponible.</CardContent></Card>;
  }
  const materialization = status.materialization;
  const outcome = materialization ? MATERIALIZATION_LABEL[materialization.state] : undefined;
  // A stale is_current flag (or a lone revision without approved provenance)
  // is NOT authoritative. Require the same trusted-current basis as Evidence.
  const trustedCurrent = status.trust_state === "trusted" &&
    status.is_current === true && status.current_basis === "trusted";
  const authorityUnresolved = status.is_current && !trustedCurrent;
  return <Card data-testid="revision-status"><CardContent className="space-y-2 pt-6 text-sm">
    <div className="flex flex-wrap items-center gap-2">
      <Badge variant={trustedCurrent ? "success" : "outline"} data-testid="revision-currency">{trustedCurrent ? <><ShieldCheck className="mr-1 h-3 w-3" />Versión vigente aprobada</> : authorityUnresolved ? "No se ha confirmado qué versión está vigente" : "No es la versión vigente"}</Badge>
      <span className="text-muted-foreground" data-testid="revision-trust">{status.trust_state ? TRUST_LABEL[status.trust_state] : "Esta versión no tiene un resultado de análisis asociado."}</span>
      {authorityUnresolved ? <p className="w-full text-muted-foreground" data-testid="revision-authority-warning">No se ha verificado cuál es la versión vigente con una base aprobada, así que no se afirma ninguna.</p> : null}
    </div>
    {outcome ? <p data-testid="revision-materialization">{outcome}</p> : null}
    {materialization?.qualifications.map((code) => <p key={code} className="text-muted-foreground" data-testid={`revision-qualification-${code}`}>{QUALIFICATION_LABEL[code] ?? "Hay un efecto pendiente de revisión."}</p>)}
  </CardContent></Card>;
}

const OUTCOME_LABEL: Record<AlertChange["outcome"], { label: string; variant: "success" | "warning" | "secondary" | "outline" }> = {
  kept: { label: "Sigue abierta", variant: "secondary" },
  resolved: { label: "Resuelta por cambio de versión", variant: "success" },
  reopened: { label: "Reabierta", variant: "warning" },
  dismissed_kept: { label: "Descartada, sin cambios", variant: "outline" },
};

// What approving this revision did to the alerts of the earlier one, read from the materialization record.
function AlertChangesCard({ status }: { status: RevisionStatus | null | undefined }) {
  if (!status || status.status === "unavailable") return null;
  const reconciliation = status.materialization?.alert_reconciliation;
  if (!reconciliation) {
    if (status.trust_state !== "proposed") return null;
    return <Card data-testid="alert-changes"><CardContent className="pt-6 text-sm text-muted-foreground"><BellRing className="mr-1 inline h-4 w-4" />Las alertas se actualizarán cuando apruebes esta nueva versión.</CardContent></Card>;
  }
  const changes = reconciliation.changes ?? [];
  const created = reconciliation.created ?? 0;
  return <Card data-testid="alert-changes"><CardHeader><CardTitle className="text-base"><BellRing className="mr-1 inline h-4 w-4" />Alertas afectadas por esta versión</CardTitle></CardHeader><CardContent className="space-y-2 text-sm">
    {changes.length === 0 && created === 0 ? <p className="text-muted-foreground">Ninguna alerta cambió con esta versión.</p> : null}
    {changes.map((change) => <div key={change.alert_id} className="flex flex-wrap items-center gap-2" data-testid={`alert-change-${change.outcome}`}>
      <Badge variant={OUTCOME_LABEL[change.outcome].variant}>{OUTCOME_LABEL[change.outcome].label}</Badge>
      <span className="font-medium">{change.title}</span>
      <span className="text-muted-foreground">{change.reason}</span>
    </div>)}
    {created > 0 ? <p className="text-muted-foreground" data-testid="alert-changes-created">{created === 1 ? "1 alerta nueva por un hallazgo de esta versión." : `${created} alertas nuevas por hallazgos de esta versión.`}</p> : null}
  </CardContent></Card>;
}

const DERIVATION_LABEL = { original: "Comparación", recomputed: "Comparación recalculada", reinterpreted: "Reinterpretación" } as const;

function OutcomeHistory({ history, shown, base }: { history: Lineage[] | undefined; shown: string | undefined; base: string }) {
  if (!history || history.length < 2) return null;
  return <Card data-testid="change-history"><CardHeader><CardTitle className="text-base">Historial de resultados</CardTitle></CardHeader><CardContent className="space-y-2 text-sm">
    {history.map((entry) => <div key={entry.event_id} className="flex flex-wrap items-center gap-2" data-testid={`history-${entry.event_id}`}>
      <span>{entry.event_type === "revision.analysis_failed" ? "Análisis fallido" : DERIVATION_LABEL[entry.derivation ?? "original"]}</span>
      <span className="text-muted-foreground">{entry.occurred_at ? new Date(entry.occurred_at).toLocaleString("es-ES") : ""}</span>
      {entry.effective ? <Badge variant="success">Resultado actual</Badge> : <Badge variant="outline">Histórico</Badge>}
      {entry.event_id === shown ? <span className="text-muted-foreground">(mostrado)</span> : entry.event_type !== "revision.analysis_failed" ? <Link className="text-primary hover:underline" href={`${base}?event=${entry.event_id}`}>Ver</Link> : null}
    </div>)}
  </CardContent></Card>;
}

// A change that needs review is a proposal: its clause pairing across revisions is not established.
function ReviewBadge({ testId }: { testId?: string }) {
  return <Badge variant="warning" data-testid={testId}><AlertTriangle className="mr-1 h-3 w-3" />Requiere revisión</Badge>;
}

function EvidenceComparison({ change }: { change: Change }) {
  const before = change.before?.full_text;
  const after = change.after?.full_text;
  const hasBefore = before?.trim();
  const hasAfter = after?.trim();
  let beforeText = before && hasBefore ? before : "Texto no disponible";
  let afterText = after && hasAfter ? after : "Texto no disponible";

  if (change.change_type === "added") {
    beforeText = "No existía en la versión anterior";
  } else if (change.change_type === "removed") {
    afterText = "Eliminada en esta versión";
  } else if (!hasBefore && !hasAfter) {
    beforeText = "Texto no disponible en la versión anterior";
    afterText = "Texto no disponible en esta versión";
  }

  return <><EvidenceSide title="Antes" text={beforeText} /><EvidenceSide title="Después" text={afterText} /></>;
}

function EvidenceSide({ title, text }: { title: string; text: string }) {
  return <section className="rounded-md border p-3"><h2 className="mb-2 text-sm font-semibold">{title}</h2><pre className="whitespace-pre-wrap break-words text-xs text-muted-foreground">{text}</pre></section>;
}

const IMPACT_LABEL = { CONFIRMED: "Impacto confirmado", CANDIDATE: "Impacto posible", UNKNOWN: "Impacto desconocido" } as const;

// Derived from persisted links only; UNKNOWN never lists targets. Stale alerts are flagged, never changed.
function ImpactPanel({ index, impact }: { index: number; impact: ChangeImpact | undefined }) {
  if (!impact) return null;
  const { status, items } = impact.assessment;
  const stale = items.filter((item) => item.target.entity_type === "alert" && item.target.potentially_stale).length;
  return <div className="md:col-span-2 flex flex-wrap items-center gap-2 text-sm" data-testid={`change-impact-${index}`}>
    <Badge variant={status === "CONFIRMED" ? "secondary" : "outline"}>{IMPACT_LABEL[status]}</Badge>
    {status === "UNKNOWN" ? <span className="text-muted-foreground">No se conoce ninguna relación guardada.</span> : <span className="text-muted-foreground">{items.length} {items.length === 1 ? "elemento vinculado" : "elementos vinculados"}</span>}
    {stale ? <span className="text-muted-foreground">· {stale} {stale === 1 ? "alerta puede estar desactualizada" : "alertas pueden estar desactualizadas"}</span> : null}
  </div>;
}

// A projection is hypothetical: it never replaces the trusted Coherence score.
function ProjectionNote({ projection }: { projection: Projection | null | undefined }) {
  if (!projection || projection.status === "none") return null;
  const unverified = projection.qualification === "provisional_unverified_temporal_identity";
  return <Card data-testid="change-detail-projection"><CardContent className="pt-6 text-sm text-muted-foreground">
    {projection.status === "provisional" && projection.projected_score != null
      ? <>Coherencia proyectada (provisional): {projection.projected_score}{projection.projected_delta != null ? ` (${projection.projected_delta > 0 ? "+" : ""}${projection.projected_delta})` : ""} — si se aprueba esta versión.</>
      : <>Coherencia proyectada no disponible.</>}
    {unverified ? <span> No se ha confirmado que las cláusulas comparadas correspondan entre sí.</span> : null}
  </CardContent></Card>;
}
