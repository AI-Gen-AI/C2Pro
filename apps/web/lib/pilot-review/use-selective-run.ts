"use client";

import { useMemo } from "react";
import { useListProjectAlertsApiV1AlertsProjectsProjectIdGet } from "@/lib/api/generated/alerts/alerts";
import { alertToFinding, type B1AlertRow } from "./alert-contract";
import { needsDecision } from "./findings";
import { selectiveReviewsFromList } from "./use-pilot-findings";

/** One B1 (ADR-034) analysis: the contract of this document revision was analysed and is decided per finding. */
export interface SelectiveDocumentState {
  documentId: string;
  revisionId: string;
  /** Findings of this revision that still wait for a decision; null when the list cannot tell. */
  pendingDecisions: number | null;
}

const NONE: ReadonlyMap<string, SelectiveDocumentState> = new Map();

/**
 * The B1 selective-review state of the project, per document, from `selective_reviews[]` of the alerts list. It is
 * the single source for Coherencia, Resumen, Documentos and Análisis: a contract "pending approval" is not a gate
 * on anything there. Same alerts query as the rest of the pilot surface, so it adds no request.
 */
export function useSelectiveRun(projectId: string): {
  selective: boolean;
  /** No hay lectura todavía: `isPending`, no `isLoading`. */
  isLoading: boolean;
  /** La lectura de alertas falló: sin datos no se puede afirmar que no quede ninguna decisión. */
  isError: boolean;
  byDocument: ReadonlyMap<string, SelectiveDocumentState>;
  /** Decisions still pending across the project's analysed documents (null when unknown). */
  pendingDecisions: number | null;
} {
  const query = useListProjectAlertsApiV1AlertsProjectsProjectIdGet(projectId, undefined);
  const data = query.data;
  const byDocument = useMemo(() => {
    const reviews = selectiveReviewsFromList(data);
    if (!reviews || reviews.length === 0) return NONE;
    const rows = ((data as { items?: unknown } | undefined)?.items ?? []) as unknown as B1AlertRow[];
    const findings = rows.flatMap((alert, index) => {
      const finding = alertToFinding(alert, index);
      return finding ? [finding] : [];
    });
    const map = new Map<string, SelectiveDocumentState>();
    // Last entry wins per document: each entry is current for its own document (B1 contract).
    for (const review of reviews) {
      map.set(review.documentId, {
        documentId: review.documentId,
        revisionId: review.revisionId,
        pendingDecisions: findings.filter(
          (finding) => finding.revisionId === review.revisionId && needsDecision(finding),
        ).length,
      });
    }
    return map as ReadonlyMap<string, SelectiveDocumentState>;
  }, [data]);
  const total = byDocument.size === 0
    ? null
    : [...byDocument.values()].reduce((sum, state) => sum + (state.pendingDecisions ?? 0), 0);
  return {
    selective: byDocument.size > 0,
    // `isLoading` es `isPending && isFetching`: sin red la petición queda en pausa, `isFetching` es
    // falso y `isLoading` también, así que «no hay lectura todavía» se colaba como «leído». Lo que
    // la guía necesita saber es si hay datos, y eso es `isPending`.
    isLoading: query.isPending,
    isError: query.isError,
    byDocument,
    pendingDecisions: total,
  };
}
