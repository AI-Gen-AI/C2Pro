/**
 * WBS Page - Work Breakdown Structure View
 *
 * TASK-FRT-164: WBS Tree UI Component
 * IR-4: read-only view of the authoritative project WBS (procurement WBS store).
 * No create/edit/move actions are offered because no served endpoint persists them.
 *
 * PC-7a (#672/#688): shows the real WBS authority state from the single resolver
 * (PC-2a.3 / ADR-029) -- NO_WBS / DRAFT_ONLY / LEGACY_UNGOVERNED / APPROVED_BASELINE --
 * instead of silently implying every WBS is an approved baseline. Dates and budget on
 * the rows below are never approved schedule/cost authority, in every state.
 *
 * PC-7b (#672, board #1049): adds a live project-alerts panel (real
 * `GET /alerts/projects/{project_id}`, via `useProjectAlerts`) with an honest count
 * -- never implied before the fetch resolves -- and source-linked navigation using
 * only a real, persisted `source_clause_id`. No clause id is ever invented here.
 *
 * Test Suite ID: TASK-1427
 */

"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { ChevronRight, ChevronDown, Expand, Loader2 } from "lucide-react";
import { useWBSTree, type WBSTreeItem } from "@/hooks/useWBSTree";
import { useProjectAlerts } from "@/hooks/useProjectAlerts";
import { TechnicalWBSReviewPanel } from "@/components/features/wbs/TechnicalWBSReviewPanel";
import { CanonicalTechnicalWBSLinksPanel } from "@/components/features/wbs/CanonicalTechnicalWBSLinksPanel";
import { CanonicalStructuredWBSLinksPanel } from "@/components/features/wbs/CanonicalStructuredWBSLinksPanel";
import { CanonicalWBSBaselinePanel } from "@/components/features/wbs/CanonicalWBSBaselinePanel";
import { CanonicalLinksOverview } from "@/components/features/wbs/CanonicalLinksOverview";
import {
  GovernedWBSChangeSetsPanel,
  type GovernedWBSLegacyNode,
} from "@/components/features/wbs/GovernedWBSChangeSetsPanel";
import type { ProjectWBSAuthority } from "@/lib/api/generated/models";

const ALERT_SEVERITY_CLASSES: Record<string, string> = {
  critical: "border-red-200 bg-red-50 text-red-900",
  high: "border-orange-200 bg-orange-50 text-orange-900",
  medium: "border-amber-200 bg-amber-50 text-amber-900",
  low: "border-muted bg-muted/50 text-muted-foreground",
};

function WBSAlertsPanel({ projectId }: { projectId: string }) {
  const { alerts, loading, error } = useProjectAlerts(projectId);

  if (loading) {
    return (
      <Card data-testid="wbs-alerts-panel">
        <CardContent className="py-4 text-sm text-muted-foreground">
          Cargando las alertas del proyecto…
        </CardContent>
      </Card>
    );
  }

  if (error) {
    return (
      <Card data-testid="wbs-alerts-panel">
        <CardContent className="py-4 text-sm text-red-800" data-testid="wbs-alerts-error">
          No se pudieron cargar las alertas del proyecto: {error.message}
        </CardContent>
      </Card>
    );
  }

  return (
    <Card data-testid="wbs-alerts-panel">
      <CardHeader className="flex flex-row items-center justify-between">
        <CardTitle>Alertas del proyecto</CardTitle>
        <span className="text-sm text-muted-foreground" data-testid="wbs-alerts-count">
          {alerts.length === 1 ? "1 alerta" : `${alerts.length} alertas`}
        </span>
      </CardHeader>
      <CardContent className="space-y-2">
        {alerts.length === 0 ? (
          <p className="text-sm text-muted-foreground">No hay alertas registradas en este proyecto.</p>
        ) : (
          alerts.map((alert) => (
            <div
              key={alert.id}
              className={`rounded-lg border p-2 text-sm ${
                ALERT_SEVERITY_CLASSES[alert.severity] ?? ALERT_SEVERITY_CLASSES.low
              }`}
              data-testid={`wbs-alert-${alert.id}`}
            >
              <div className="flex items-center justify-between gap-2">
                <span>{alert.title}</span>
                {alert.clauseId ? (
                  alert.addressableClauseId && alert.sourceDocumentId ? (
                    <Link
                      href={
                        `/projects/${encodeURIComponent(projectId)}/evidence` +
                        `?documentId=${encodeURIComponent(alert.sourceDocumentId)}` +
                        `&highlightId=${encodeURIComponent(alert.addressableClauseId)}`
                      }
                      className="shrink-0 font-mono text-xs underline"
                      aria-label={`Ver la evidencia de ${alert.addressableClauseId}`}
                      data-testid={`wbs-alert-${alert.id}-evidence-link`}
                    >
                      {alert.clauseId}
                    </Link>
                  ) : (
                    // A clause was reported by the detector but is not yet
                    // persisted/addressable -- shown for context, never linked.
                    <span
                      className="shrink-0 font-mono text-xs opacity-70"
                      data-testid={`wbs-alert-${alert.id}-clause`}
                    >
                      {alert.clauseId}
                    </span>
                  )
                ) : null}
              </div>
              {alert.structuredSources?.length ? (
                <ul className="mt-1 space-y-0.5 text-xs" data-testid={`wbs-alert-${alert.id}-sources`}>
                  {alert.structuredSources.map((source) => (
                    <li key={`${source.family}${source.revisionId}${source.sourceLocator}`}>
                      <Link
                        className="font-mono underline"
                        href={
                          `/projects/${encodeURIComponent(projectId)}/evidence` +
                          `?documentId=${encodeURIComponent(source.documentId)}` +
                          `&revisionId=${encodeURIComponent(source.revisionId)}` +
                          `&locator=${encodeURIComponent(source.sourceLocator)}` +
                          (source.blobSha256 ? `&expectedHash=${encodeURIComponent(source.blobSha256)}` : "")
                        }
                      >
                        {source.family === "budget" ? "Partida del presupuesto" : "Actividad del cronograma"} {source.sourceLocator}
                      </Link>
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ))
        )}
      </CardContent>
    </Card>
  );
}

const AUTHORITY_BANNER_CLASSES: Record<string, string> = {
  APPROVED_BASELINE: "border-green-200 bg-green-50 text-green-900",
  DRAFT_ONLY: "border-blue-200 bg-blue-50 text-blue-900",
  LEGACY_UNGOVERNED: "border-amber-200 bg-amber-50 text-amber-900",
  NO_WBS: "border-muted bg-muted/50 text-muted-foreground",
};

function WBSAuthorityBanner({ authority }: { authority: ProjectWBSAuthority }) {
  const bannerClasses =
    AUTHORITY_BANNER_CLASSES[authority.display_state] ?? AUTHORITY_BANNER_CLASSES.NO_WBS;

  return (
    <div
      className={`rounded-lg border p-3 ${bannerClasses}`}
      data-testid="wbs-authority-banner"
      data-authority-state={authority.display_state}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-medium" data-testid="wbs-authority-label">
            {authority.scope_label}
          </p>
          {authority.display_state === "APPROVED_BASELINE" && authority.applied_at ? (
            <p className="text-xs opacity-80" data-testid="wbs-authority-applied-at">
              Aprobado el {authority.applied_at.slice(0, 10)}
            </p>
          ) : null}
        </div>
        {authority.draft_exists && authority.display_state !== "DRAFT_ONLY" ? (
          <span
            className="rounded border px-2 py-0.5 text-xs"
            data-testid="wbs-authority-draft-pending"
          >
            Cambio de WBS abierto
          </span>
        ) : null}
      </div>
      <p className="mt-1 text-xs opacity-80" data-testid="wbs-authority-disclaimer">
        Las fechas y el presupuesto de abajo son solo informativos: no son un cronograma ni un coste aprobados.
      </p>
    </div>
  );
}

function labelItemType(itemType: string | null | undefined): string | null {
  if (!itemType) return null;
  const words = itemType.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function plannedWindow(item: WBSTreeItem): string {
  const start = item.plannedStart?.slice(0, 10);
  const end = item.plannedEnd?.slice(0, 10);
  if (!start && !end) return "Sin planificar";
  return `${start ?? "?"} → ${end ?? "?"}`;
}

function legacyNodeChoices(
  items: WBSTreeItem[],
  parentId: string | null = null,
): GovernedWBSLegacyNode[] {
  return items.flatMap((item, index) => [
    { id: item.id, code: item.code, name: item.name, parentId, position: index + 1 },
    ...legacyNodeChoices(item.children, item.id),
  ]);
}

interface WBSTreeRowProps {
  item: WBSTreeItem;
  level?: number;
  expandedItems: Set<string>;
  onToggleExpand: (id: string) => void;
}

function WBSTreeRow({
  item,
  level = 0,
  expandedItems,
  onToggleExpand,
}: WBSTreeRowProps) {
  const isExpanded = expandedItems.has(item.id);
  const hasChildren = item.children.length > 0;
  const typeLabel = labelItemType(item.itemType);

  return (
    <div>
      <div
        className="flex items-center gap-2 py-2 hover:bg-muted/50"
        style={{ paddingLeft: `${level * 24}px` }}
        data-testid={`wbs-item-${item.id}`}
      >
        {hasChildren ? (
          <button
            onClick={() => onToggleExpand(item.id)}
            className="rounded p-1 hover:bg-muted"
            data-testid={`wbs-expand-${item.id}`}
            aria-label={`${isExpanded ? "Contraer" : "Expandir"} ${item.code}`}
          >
            {isExpanded ? (
              <ChevronDown className="h-4 w-4" />
            ) : (
              <ChevronRight className="h-4 w-4" />
            )}
          </button>
        ) : (
          <span className="w-6" />
        )}

        <span
          className="w-20 font-mono text-sm text-muted-foreground"
          data-testid={`wbs-item-code-${item.code}`}
        >
          {item.code}
        </span>

        <div className="flex flex-1 items-center gap-2">
          <span className="font-medium">{item.name}</span>
          {typeLabel ? (
            <span className="rounded border px-1.5 py-0.5 text-xs text-muted-foreground">
              {typeLabel}
            </span>
          ) : null}
        </div>

        <span
          className="w-56 text-right text-sm text-muted-foreground"
          data-testid={`wbs-item-${item.id}-planned`}
        >
          {plannedWindow(item)}
        </span>
      </div>

      {isExpanded &&
        item.children.map((child) => (
          <WBSTreeRow
            key={child.id}
            item={child}
            level={level + 1}
            expandedItems={expandedItems}
            onToggleExpand={onToggleExpand}
          />
        ))}
    </div>
  );
}

export default function ProjectWBSPage() {
  const params = useParams();
  const projectId = params.id as string;

  const {
    items,
    totalItems,
    coverage,
    authority,
    isLoading,
    isError,
    error,
    expandedItems,
    toggleExpanded,
    expandAll,
  } = useWBSTree({ projectId });
  const legacyNodes = legacyNodeChoices(items);

  if (isLoading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (isError) {
    return (
      <div className="rounded-lg border border-red-200 bg-red-50 p-4">
        <p className="text-red-800">No se pudo cargar el desglose (WBS): {error?.message}</p>
      </div>
    );
  }

  return (
    <div className="space-y-6" data-testid="wbs-tree-view">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold">Desglose de trabajo (WBS)</h1>
          <p className="text-muted-foreground">
            Vista del WBS oficial, con los cambios propuestos gestionados por separado
          </p>
        </div>
        <Button
          variant="outline"
          onClick={expandAll}
          data-testid="wbs-expand-all-button"
        >
          <Expand className="mr-2 h-4 w-4" />
          Expandir todo
        </Button>
      </div>

      {authority ? <WBSAuthorityBanner authority={authority} /> : null}

      {coverage ? (
        <p className="text-sm text-muted-foreground" data-testid="wbs-coverage-summary">
          {coverage.total_items === 1 ? "1 elemento" : `${coverage.total_items} elementos`} en total ·{" "}
          {coverage.items_with_budget} con presupuesto · {coverage.items_with_dates} con fechas
          {coverage.approved_scope_items ? (
            <> · {coverage.approved_scope_items} en la línea base aprobada</>
          ) : null}
          {coverage.unapproved_legacy_items ? (
            <> · {coverage.unapproved_legacy_items} heredados sin aprobar</>
          ) : null}
        </p>
      ) : null}

      <GovernedWBSChangeSetsPanel
        projectId={projectId}
        legacyNodes={legacyNodes}
        allowInitialImport={authority?.display_state === "NO_WBS" || authority?.display_state === "DRAFT_ONLY"}
      />
      <CanonicalWBSBaselinePanel projectId={projectId} authority={authority} />
      <CanonicalLinksOverview projectId={projectId} authority={authority} />
      <WBSAlertsPanel projectId={projectId} />
      <TechnicalWBSReviewPanel projectId={projectId} authority={authority} />
      <CanonicalTechnicalWBSLinksPanel projectId={projectId} />
      <CanonicalStructuredWBSLinksPanel projectId={projectId} />

      <Card data-testid="wbs-tree">
        <CardHeader className="flex flex-row items-center justify-between">
          <CardTitle>Estructura del proyecto</CardTitle>
          {totalItems !== null && items.length > 0 ? (
            <span className="text-sm text-muted-foreground">
              {totalItems === 1 ? "1 elemento" : `${totalItems} elementos`}
            </span>
          ) : null}
        </CardHeader>
        <CardContent className="space-y-2">
          {items.length > 0 ? (
            items.map((item) => (
              <WBSTreeRow
                key={item.id}
                item={item}
                expandedItems={expandedItems}
                onToggleExpand={toggleExpanded}
              />
            ))
          ) : (
            <div className="py-8 text-center text-muted-foreground">
              No hay elementos de WBS registrados en este proyecto.
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
