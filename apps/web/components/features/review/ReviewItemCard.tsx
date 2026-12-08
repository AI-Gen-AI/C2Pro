/**
 * Test Suite ID: TS-FRT-HITL-QUEUE-001
 */
'use client';

import { isSelectiveItem } from '@/lib/pilot-review/selective';
import Link from 'next/link';
import {
  AlertTriangle,
  ArrowUpCircle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  XCircle,
} from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { reviewSourceLinks } from './review-source-links';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import type { ReviewItemResponse } from '@/lib/api/generated/models';
import { ReviewStatus } from '@/lib/api/generated/models/reviewStatus';

import { statusToToken, severityToToken } from '@/lib/ui/severity-tokens';
import { evidenceHref } from '@/lib/pilot-review/evidence-link';
import {
  findingSeverity,
  REVIEW_COPY,
  evaluatedReviewConfidence,
  isBackendEnglishReason,
  LEGACY_REVIEW_REASON,
  localizeBackendMeaning,
} from './review-copy';

type ReviewItemCardProps = {
  item: ReviewItemResponse;
  projectId: string;
  reviewerIdentityReady: boolean;
  /** A decision for this row was already submitted; wait for the refreshed queue. */
  actionsLocked?: boolean;
  /**
   * S5-02: the server says this user lacks APPROVE_CANDIDATE on the review's project. Approve/Reject are then not
   * offered (the server refuses them anyway; this is not the security boundary).
   */
  finalDecisionNotGranted?: boolean;
  /** UI gate only; the API revalidates the ledger before final approval. */
  finalApprovalReady?: boolean;
  /**
   * B1 (ADR-034): findings are decided one by one and the server refuses whole-analysis approve/reject (409). The
   * whole-analysis actions are not rendered at all; legacy runs keep them.
   */
  perFindingDecisions?: boolean;
  onApprove: (item: ReviewItemResponse) => void;
  onReject: (item: ReviewItemResponse) => void;
  /** S5: the per-finding decision surface of a pending analysis review (provided by the page). */
  renderFindings?: (item: ReviewItemResponse) => ReactNode;
  /**
   * Internal identifiers, workflow flags and raw item_data are for administrators only.
   * Default off: end users never see them. Presentation only, not an access boundary.
   */
  showTechnicalDetails?: boolean;
};

function statusLabel(status: string): string {
  switch (status) {
    case ReviewStatus.DRAFT:
      return 'Borrador';
    case ReviewStatus.PENDING_REVIEW_REQUIRED:
      return 'Pendiente de revisión';
    case ReviewStatus.PENDING_REVIEW_CONDITIONAL:
      return 'Revisión condicionada';
    case ReviewStatus.APPROVED:
      return 'Aprobado';
    case ReviewStatus.REJECTED:
      return 'Rechazado';
    case ReviewStatus.ESCALATED:
      return 'Escalado';
    case ReviewStatus.CLOSED:
      return 'Cerrado';
    default:
      return 'Sin clasificar';
  }
}

const ITEM_TYPE_LABEL: Record<string, string> = {
  alert: 'Alerta',
  coherence_alert: 'Alerta de coherencia',
  budget: 'Presupuesto',
  schedule: 'Cronograma',
  contract: 'Contrato',
  finding: 'Hallazgo',
  technical_spec: 'Especificación técnica',
  wbs: 'Estructura de desglose (WBS)',
  stakeholder: 'Parte interesada',
  raci: 'Matriz RACI',
};

/** Spanish name of a review item type; an unknown backend value is never shown raw. */
function itemTypeLabel(type: string): string {
  return ITEM_TYPE_LABEL[type] ?? 'Otro elemento';
}

function statusColor(status: string): string {
  return statusToToken(status);
}

function impactColor(impact: string): string {
  return severityToToken(impact);
}

function StatusIcon({ status }: { status: string }) {
  switch (status) {
    case ReviewStatus.APPROVED:
      return <CheckCircle2 className="h-4 w-4 text-green-600" />;
    case ReviewStatus.REJECTED:
      return <XCircle className="h-4 w-4 text-red-600" />;
    case ReviewStatus.ESCALATED:
      return <ArrowUpCircle className="h-4 w-4 text-orange-600" />;
    case ReviewStatus.PENDING_REVIEW_REQUIRED:
    case ReviewStatus.PENDING_REVIEW_CONDITIONAL:
      return <Clock className="h-4 w-4 text-yellow-600" />;
    default:
      return <AlertTriangle className="h-4 w-4 text-gray-400" />;
  }
}

function formatDate(dateStr: string | null | undefined): string | null {
  if (!dateStr) return null;
  return new Date(dateStr).toLocaleDateString('es-ES', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** Spanish label for the review's priority level; never the raw enum. */
function impactLabel(level: string): string {
  return findingSeverity(level) ?? 'Sin evaluar';
}

function isOverdue(slaDueDate: string): boolean {
  return new Date(slaDueDate) < new Date();
}

function getString(data: ReviewItemResponse['item_data'], key: string): string | null {
  const value = data?.[key];
  return typeof value === 'string' && value.trim().length > 0 ? value.trim() : null;
}

function firstString(data: ReviewItemResponse['item_data'], keys: string[]): string | null {
  for (const key of keys) {
    const value = getString(data, key);
    if (value) return value;
  }
  return null;
}

function readGapReason(coverage: Record<string, unknown> | null, ordinal: number): string {
  const gaps = Array.isArray(coverage?.gaps) ? coverage.gaps : [];
  const records = gaps.filter((gap): gap is Record<string, unknown> =>
    Boolean(gap && typeof gap === 'object' && !Array.isArray(gap) && gap.ordinal === ordinal));
  return records.length === 1
    ? firstString(records[0], ['blocked_detail', 'reason', 'failure_kind']) ?? 'Motivo no informado'
    : 'Motivo no informado';
}

/** Read only the A16a server projection. A manual closure is not AI examination. */
function readN4GapClosure(
  coverage: Record<string, unknown> | null,
  ordinal: number,
): { valid: false } | { valid: true; reason: string; reviewer: string; closedAt: string } | null {
  const gaps = Array.isArray(coverage?.gaps) ? coverage.gaps : [];
  const records = gaps.filter((gap): gap is Record<string, unknown> =>
    Boolean(gap && typeof gap === 'object' && !Array.isArray(gap) && gap.ordinal === ordinal));
  if (!records.some(gap => gap.closure_kind === 'HUMAN_WAIVED_GAP' || gap.resolution === 'CLOSED_MANUALLY')) {
    return null;
  }
  const gap = records[0];
  const reason = gap.closed_reason;
  const reviewer = gap.closed_by;
  const closedAt = gap.closed_at;
  if (records.length !== 1 || coverage?.schema_version !== 'n4-coverage-v1' ||
    coverage.status !== 'COMPLETE_WITH_GAPS' ||
    typeof coverage.run_id !== 'string' || !coverage.run_id.trim() ||
    typeof coverage.source_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(coverage.source_sha256) ||
    gap.closure_kind !== 'HUMAN_WAIVED_GAP' || gap.resolution !== 'CLOSED_MANUALLY' ||
    typeof reason !== 'string' || !reason.trim() ||
    typeof reviewer !== 'string' || !reviewer.trim() ||
    typeof closedAt !== 'string' || !/^\d{4}-\d{2}-\d{2}T.*(?:Z|\+00:00)$/.test(closedAt) ||
    !Number.isFinite(Date.parse(closedAt))) {
    return { valid: false };
  }
  return { valid: true, reason, reviewer, closedAt };
}

function hasData(data: ReviewItemResponse['item_data']): boolean {
  return Boolean(data && Object.keys(data).length > 0);
}

type WbsReviewEvidence = {
  code: string;
  name: string;
  sourceQuote: string | null;
  foundInAnalysisText: boolean;
};

function readWbsEvidence(data: ReviewItemResponse['item_data']): WbsReviewEvidence[] {
  const raw: unknown = data?.['wbs_source_evidence'];
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item: unknown) => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return [];
    const row = item as Record<string, unknown>;
    if (typeof row.code !== 'string') return [];
    const found = row.found_in_analysis_text === true;
    return [{
      code: row.code,
      name: typeof row.name === 'string' ? row.name : '',
      sourceQuote: found && typeof row.source_quote === 'string' ? row.source_quote : null,
      foundInAnalysisText: found,
    }];
  });
}

// Default outcome copy, used only when the backend didn't supply
// item_data.approve_meaning / reject_meaning (older review rows created
// before this field existed). Never shown for a graph-resumable review,
// whose approve/reject meanings always come from the backend.
const DEFAULT_APPROVE_MEANING = 'Marca este elemento como aprobado.';
const DEFAULT_REJECT_MEANING = 'Marca este elemento como rechazado y registra el motivo indicado.';
// ADR-032: a structured-source review gates trust in ONE immutable Budget/Schedule file only.
const STRUCTURED_APPROVE_MEANING =
  'Da por buena como fuente aprobada este archivo exacto de presupuesto o cronograma. No aprueba costes, fechas, una línea base del WBS, la salud del proyecto ni la coherencia, y no crea ningún vínculo con el WBS.';
const STRUCTURED_REJECT_MEANING =
  'Rechaza esta fuente: no se considerará fiable y no se podrá vincular al WBS. Se registra el motivo.';

/** Why Approve/Reject are disabled, first reason wins; undefined when enabled. */
function actionsBlockedReason(state: {
  actionsLocked: boolean;
  exactIdentityMissing: boolean;
  candidatePending: boolean;
  reviewerIdentityReady: boolean;
  finalDecisionNotGranted: boolean;
}): string | undefined {
  if (state.finalDecisionNotGranted) {
    return 'No tienes permiso para aprobar o rechazar la revisión de este proyecto. Pide a un administrador del proyecto el permiso de aprobación.';
  }
  if (state.actionsLocked) return 'Decisión enviada. Actualizando la cola...';
  if (state.exactIdentityMissing) {
    return 'La identidad exacta de la revisión no está disponible. Actualiza la cola antes de decidir.';
  }
  if (state.candidatePending) return 'Preparando el análisis para su revisión...';
  if (!state.reviewerIdentityReady) return 'Cargando tu identidad...';
  return undefined;
}

// Presentation-only segmentation of numbered reviewer prose. It does NOT
// convert model claims into verified evidence or per-finding decisions.
function parseCritiqueObservations(notes: string): { number: number; title: string; body: string }[] | null {
  const headers = Array.from(notes.matchAll(/^\s{0,3}(\d{1,2})\.\s+([^\n:—–]{5,120}?)(?:\s+[—–-]\s+|:[ \t]*)/gm));
  if (headers.length < 2) return null;

  return headers.map((match, index) => {
    const start = (match.index ?? 0) + match[0].length;
    const end = headers[index + 1]?.index ?? notes.length;
    return {
      number: Number(match[1]),
      title: match[2].trim(),
      body: notes.slice(start, end).trim(),
    };
  });
}

export function ReviewItemCard({
  item,
  projectId,
  reviewerIdentityReady,
  actionsLocked = false,
  finalDecisionNotGranted = false,
  finalApprovalReady,
  perFindingDecisions = false,
  onApprove,
  onReject,
  renderFindings,
  showTechnicalDetails = false,
}: ReviewItemCardProps) {
  const [expanded, setExpanded] = useState(false);
  const [rawOpen, setRawOpen] = useState(false);
  const overdue = isOverdue(item.sla_due_date);
  // C2PRO #714: ESCALATED is still awaiting a (senior) human decision and is
  // decided through the same exact-row resume path.
  const isPending =
    item.current_status === ReviewStatus.PENDING_REVIEW_REQUIRED ||
    item.current_status === ReviewStatus.PENDING_REVIEW_CONDITIONAL ||
    item.current_status === ReviewStatus.ESCALATED;
  // C2PRO #714: the exact analysis candidate is not persisted/bound yet.
  // The backend refuses a decision regardless; never offer one here.
  const candidatePending = item.decision_ready === false;

  // C2PRO P0b HITL review UX hotfix: a reviewer needs a real decision
  // title, the reason a human is in the loop at all, what the model
  // actually concluded, and what each action does -- not a bare item_id.
  // These fields come from item_data when the backend supplied them
  // (human_interrupt_node, for graph-gated reviews); firstString/getString
  // return null when absent, so nothing here is invented -- the card falls
  // back to the generic item_type/summary fields other review producers
  // already populate.
  const documentFilename = getString(item.item_data, 'document_filename');
  const summary = firstString(item.item_data, ['summary', 'message', 'description']);
  const category = getString(item.item_data, 'category');
  const reason = getString(item.item_data, 'reason');
  const modelConclusion = getString(item.item_data, 'critique_notes');
  const critiqueDisabled = Boolean(modelConclusion && /^N12 critique disabled \(C2PRO_N12_MODE=off\)/.test(modelConclusion));
  const critiqueObservations = modelConclusion && !critiqueDisabled ? parseCritiqueObservations(modelConclusion) : null;
  const structuredSource = item.trust_kind === 'structured_source';
  // B1 (review_mode=SELECTIVE_PER_FINDING): `resumable` is ignored; the item is an analysis review decided per finding.
  const selectiveItem = isSelectiveItem(item);
  const perFindingMode = perFindingDecisions || selectiveItem;
  const isAnalysisReview = Boolean(
    selectiveItem ||
      (item.resumable && !structuredSource && (modelConclusion || item.candidate_binding)),
  );
  const coverage = item.item_data?.['n4_coverage'];
  const coveragePresent = Object.prototype.hasOwnProperty.call(item.item_data ?? {}, 'n4_coverage');
  const n4 = coverage && typeof coverage === 'object' && !Array.isArray(coverage)
    ? coverage as Record<string, unknown> : null;
  const total = n4?.total_windows;
  const examined = n4?.examined_windows;
  const gapOrdinals = typeof total === 'number' && Number.isSafeInteger(total) && total > 0 && Array.isArray(n4?.gap_windows)
    ? [...new Set(n4.gap_windows.filter((ordinal): ordinal is number =>
      typeof ordinal === 'number' && Number.isSafeInteger(ordinal) && ordinal >= 0 && ordinal < total))]
    : [];
  // Coverage completeness is informational only, including for human-waived gaps.
  const coverageIncomplete = coveragePresent && !(n4?.schema_version === 'n4-coverage-v1' &&
    n4.status === 'COMPLETE' && typeof n4.run_id === 'string' && n4.run_id.trim() &&
    typeof n4.source_sha256 === 'string' && /^[a-f0-9]{64}$/.test(n4.source_sha256) &&
    typeof total === 'number' && Number.isSafeInteger(total) && total > 0 && examined === total &&
    Array.isArray(n4.gap_windows) && n4.gap_windows.length === 0 && Array.isArray(n4.gaps) && n4.gaps.length === 0);
  // A16c decides N4 coverage eligibility; it does not replace individual finding readiness.
  const n4ApprovalBlocked = item.approvable === false || (coveragePresent && item.approvable !== true);
  const finalApprovalBlocked = n4ApprovalBlocked || (isAnalysisReview && finalApprovalReady === false);
  // G1: pre-HITL evidence is a textual match, NOT semantic source approval.
  const wbsEvidence = readWbsEvidence(item.item_data);
  const wbsEvidenceSupplied = typeof item.item_data?.['wbs_source_evidence_passed'] === 'boolean';
  const wbsApprovalBlocked =
    item.item_data?.['doc_type'] === 'technical_spec' &&
    item.item_data?.['wbs_source_evidence_passed'] === false;
  const wbsVerified = wbsEvidence.filter((entry) => entry.foundInAnalysisText).length;
  const approveMeaning =
    localizeBackendMeaning(getString(item.item_data, 'approve_meaning')) ??
    (structuredSource
      ? STRUCTURED_APPROVE_MEANING
      : item.resumable
        ? null
        : DEFAULT_APPROVE_MEANING);
  const rejectMeaning =
    localizeBackendMeaning(getString(item.item_data, 'reject_meaning')) ??
    (structuredSource
      ? STRUCTURED_REJECT_MEANING
      : item.resumable
        ? null
        : DEFAULT_REJECT_MEANING);

  const title = structuredSource
    ? `Confiar en la fuente estructurada (${itemTypeLabel(item.item_type)})`
    : documentFilename
    ? `Aprobar el análisis de ${documentFilename}`
    : (firstString(item.item_data, ['title', 'summary', 'message', 'description', 'category']) ??
      itemTypeLabel(item.item_type));

  const documentId = firstString(item.item_data, [
    'document_id',
    'documentId',
    'source_document_id',
    'evidence_document_id',
  ]);
  const citedSourceLinks = reviewSourceLinks(projectId, item.item_data);
  const createdAt = formatDate(item.created_at);
  const slaDueDate = formatDate(item.sla_due_date);
  const reviewedAt = formatDate(item.approved_at);

  // A literal, exact 0% is far more likely to mean "never evaluated for
  // this review type" than a genuine zero out of a continuous confidence
  // distribution -- showing it as a real score would misrepresent it.
  // Legacy reviews lack a measured flag, so preserve their conservative
  // "not evaluated" presentation at zero. New exact-candidate reviews
  // distinguish an assessed 0.0 from an unknown routing sentinel.
  const confidenceIsMeaningful = evaluatedReviewConfidence(item) !== null;

  const exactIdentityMissing = !item.row_id;
  const actionsDisabled =
    !reviewerIdentityReady || actionsLocked || candidatePending || exactIdentityMissing || finalDecisionNotGranted;
  const actionsTitle = actionsBlockedReason({
    actionsLocked,
    exactIdentityMissing,
    candidatePending,
    reviewerIdentityReady,
    finalDecisionNotGranted,
  });

  return (
    <div className="rounded-lg border bg-card" data-testid={`review-item-${item.item_id}`}>
      {/* Findings come first; final actions follow the complete analysis, also on desktop. */}
      <div className="flex flex-col gap-3 p-4">
        <div className="flex min-w-0 flex-1 items-start gap-3 sm:gap-4">
        <StatusIcon status={item.current_status} />

        <div className="min-w-0 flex-1 break-words">
          <div className="flex flex-wrap items-center gap-2">
            <span className="min-w-0 break-words font-medium">{title}</span>
            <Badge className={statusColor(item.current_status)}>
              {statusLabel(item.current_status)}
            </Badge>
            {isAnalysisReview ? null : item.impact_level ? (
              <Badge className={impactColor(item.impact_level)}>{impactLabel(item.impact_level)}</Badge>
            ) : null}
            {confidenceIsMeaningful ? (
              <Badge variant="outline">Confianza {(item.confidence * 100).toFixed(0)}%</Badge>
            ) : null}
            {overdue && isPending ? <Badge variant="destructive">Vencido</Badge> : null}
          </div>

          {/* The backend's own reason is English free text: never the headline of an analysis review. */}
          {isAnalysisReview ? (
            <p className="mt-1 text-sm">
              Revisa los hallazgos que requieren tu decisión y confirma o descarta cada uno.
            </p>
          ) : reason ? (
            <p className="mt-1 text-sm" data-testid={`review-reason-${item.item_id}`}>
              {isBackendEnglishReason(reason) ? LEGACY_REVIEW_REASON : reason}
            </p>
          ) : null}
          {summary && summary !== title ? (
            <p className="mt-1 text-sm text-muted-foreground">{summary}</p>
          ) : null}

          {modelConclusion && !critiqueDisabled ? (
            <details className="mt-2 rounded-md border bg-muted/30 p-3 text-sm" data-testid={`critique-disclosure-${item.item_id}`}>
              <summary className="cursor-pointer font-medium">
                Observaciones de IA (sin verificar) · {critiqueObservations ? `${critiqueObservations.length} observaciones` : "notas de revisión"}
                <span className="ml-2 text-xs font-normal text-muted-foreground">Ver comentarios del modelo</span>
              </summary>
              <div className="mt-2">
              {critiqueObservations ? (
                <div className="space-y-2">
                  <p className="font-medium">
                    {critiqueObservations.length} observaciones de la crítica de IA sin verificar
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Comentarios preliminares del modelo, no son hallazgos verificados. Comprueba la evidencia
                    de la fuente original antes de aprobar o rechazar el análisis completo.
                  </p>
                  {critiqueObservations.map((observation) => (
                    <details
                      key={observation.number}
                      className="rounded-md border border-border/70 bg-background/80 p-2"
                    >
                      <summary className="cursor-pointer font-medium">
                        {observation.number}. {observation.title}
                      </summary>
                      <p className="mt-2 whitespace-pre-wrap break-words text-muted-foreground">
                        {observation.body}
                      </p>
                    </details>
                  ))}
                </div>
              ) : (
                <>
                  <span className="font-medium text-muted-foreground">
                    Crítica del modelo sin verificar:{' '}
                  </span>
                  <span className="whitespace-pre-wrap break-words">{modelConclusion}</span>
                </>
              )}
              </div>
            </details>
          ) : null}

          {wbsEvidenceSupplied ? (
            <div className="mt-2 rounded-md border p-3 text-sm" data-testid={`review-wbs-evidence-${item.item_id}`}>
              <p className="font-medium">
                Coincidencias con el texto de origen del WBS: {wbsVerified}/{wbsEvidence.length}
              </p>
              <p className="mt-1 text-xs text-muted-foreground">
                Una coincidencia literal en el texto analizado no es una aprobación de fondo ni una firma verificada del archivo original.
              </p>
              {wbsApprovalBlocked ? (
                <p className="mt-1 text-xs text-amber-700" data-testid={`review-wbs-unverified-${item.item_id}`}>
                  La evidencia de origen está incompleta. La aprobación está bloqueada: revisa y rechaza, o pide una corrección.
                </p>
              ) : null}
              {wbsEvidence.length ? (
                <details className="mt-2">
                  <summary className="cursor-pointer font-medium">Ver las citas de origen del WBS</summary>
                  <ul className="mt-2 space-y-2">
                    {wbsEvidence.map((entry, index) => (
                      <li key={`${entry.code}-${index}`} className="rounded border p-2">
                        <span className="font-medium">{entry.code} — {entry.name}</span>
                        {entry.foundInAnalysisText && entry.sourceQuote ? (
                          <p className="mt-1 whitespace-pre-wrap break-words text-xs">
                            Texto encontrado en el documento analizado: «{entry.sourceQuote}»
                          </p>
                        ) : (
                          <p className="mt-1 text-xs text-amber-700">
                            No hay una cita literal que coincida. Es una propuesta del modelo sin verificar.
                          </p>
                        )}
                      </li>
                    ))}
                  </ul>
                </details>
              ) : null}
            </div>
          ) : null}

          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
            {category ? <span>Categoría: {category}</span> : null}
            {slaDueDate ? <span>Revisar antes de: {slaDueDate}</span> : null}
            {createdAt ? <span>Creado: {createdAt}</span> : null}
            {item.approved_by ? <span>Revisor: {item.approved_by}</span> : null}
            {reviewedAt ? <span>Revisado: {reviewedAt}</span> : null}
            {documentId ? (
              <Link
                className="font-medium text-primary underline-offset-4 hover:underline"
                href={evidenceHref({
                  projectId,
                  documentId,
                  page: typeof item.item_data?.['page_number'] === 'number' ? item.item_data['page_number'] : null,
                  returnReviewItemId: item.item_id,
                })}
              >
                Ver evidencia
              </Link>
            ) : null}
            {citedSourceLinks.map((source) => (
              <Link
                key={source.key}
                href={`${source.href}&returnReviewItemId=${encodeURIComponent(item.item_id)}`}
                className="font-medium text-primary underline-offset-4 hover:underline"
                title="Pendiente de que el servidor verifique la versión del documento y la cláusula de origen"
              >
                {source.label}
              </Link>
            ))}
          </div>

          {isPending && !structuredSource && item.row_id && !candidatePending && renderFindings
            ? renderFindings(item)
            : null}

          {isPending && coverageIncomplete ? (
            <div className="mt-2 space-y-2 rounded-md border p-3 text-sm" role="status">
              <p>La cobertura del análisis está incompleta o sin verificar. Una dispensa humana no demuestra que la IA haya examinado la sección.</p>
              {gapOrdinals.map(ordinal => {
                const closure = readN4GapClosure(n4, ordinal);
                if (closure) {
                  return closure.valid ? (
                    <div key={ordinal} className="space-y-1 rounded border p-2" data-testid={`n4-human-waiver-${ordinal}`}>
                      <p className="font-medium">Sección {ordinal + 1} de {String(total)}: dispensa humana registrada (no examinada por la IA)</p>
                      <dl className="space-y-1 text-xs">
                        <div><dt className="font-medium">Motivo</dt><dd className="whitespace-pre-wrap break-words">{closure.reason}</dd></div>
                        <div><dt className="font-medium">Registrado por (identificador del revisor)</dt><dd className="break-all">{closure.reviewer}</dd></div>
                        <div><dt className="font-medium">Registrado el (UTC)</dt><dd><time dateTime={closure.closedAt}>{closure.closedAt}</time></dd></div>
                      </dl>
                      <p className="text-xs text-muted-foreground">Es una decisión humana sobre una laguna de cobertura, no prueba de que la sección se haya examinado o aprobado.</p>
                    </div>
                  ) : (
                    <p key={ordinal} data-testid={`n4-closure-unverified-${ordinal}`}>
                      Sección {ordinal + 1} de {String(total)}: el registro de cierre está incompleto o sin verificar. La IA no examinó la sección.
                    </p>
                  );
                }
                return (
                  <Button key={ordinal} type="button" variant="outline" disabled>
                    Sección {ordinal + 1} de {String(total)} no analizada: {readGapReason(n4, ordinal)}. Reintento pendiente del flujo autorizado.
                  </Button>
                );
              })}
            </div>
          ) : null}

          {isPending && !(isAnalysisReview && perFindingMode) && (approveMeaning || rejectMeaning) ? (
            <div className="mt-2 space-y-0.5 text-xs text-muted-foreground">
              {approveMeaning ? (
                <p>
                  <span className="font-medium text-green-700">Aprobar:</span> {approveMeaning}
                </p>
              ) : null}
              {rejectMeaning ? (
                <p>
                  <span className="font-medium text-red-700">Rechazar:</span> {rejectMeaning}
                </p>
              ) : null}
            </div>
          ) : null}
        </div>
        </div>

        <div className="mt-1 flex flex-wrap items-center justify-end gap-2 border-t pt-3" data-testid={`review-actions-${item.item_id}`}>
          {isPending && isAnalysisReview && perFindingMode ? (
            <p className="w-full text-xs text-muted-foreground" role="status" data-testid={`review-per-finding-${item.item_id}`}>
              Confirma o marca «No procede» en cada hallazgo, arriba. Este análisis no tiene una aprobación final: no se aprueba el contrato desde esta pantalla.
            </p>
          ) : isPending ? (
            <>
              <Button
                size="sm"
                variant="outline"
                className="h-auto whitespace-normal text-green-600 hover:bg-green-50"
                disabled={actionsDisabled || wbsApprovalBlocked || finalApprovalBlocked}
                title={actionsTitle ?? (finalApprovalBlocked ? (n4ApprovalBlocked ? 'La aprobación final no está disponible según el servidor' : 'Revisa y confirma primero cada hallazgo. Si los hallazgos no cargan, reintenta antes de la aprobación final.') : wbsApprovalBlocked ? 'Evidencia de origen del WBS incompleta: aprobación bloqueada' : undefined)}
                onClick={() => onApprove(item)}
                data-testid={`approve-${item.item_id}`}
              >
                {isAnalysisReview ? REVIEW_COPY.final : 'Aprobar'}
              </Button>
              <Button
                size="sm"
                variant="outline"
                className="text-red-600 hover:bg-red-50"
                disabled={actionsDisabled}
                title={actionsTitle}
                onClick={() => onReject(item)}
                data-testid={`reject-${item.item_id}`}
              >
                Rechazar
              </Button>
              {finalApprovalBlocked ? (
                <p className="w-full text-xs text-amber-700" role="status" data-testid={`review-final-blocked-${item.item_id}`}>
                  {n4ApprovalBlocked
                    ? 'La aprobación final no está disponible según el servidor.'
                    : 'Revisa todos los hallazgos de arriba antes de aprobar este análisis. Si el panel de hallazgos no está disponible, no significa que no haya riesgos.'}
                </p>
              ) : null}
              {candidatePending ? (
                <span
                  className="text-xs text-muted-foreground"
                  data-testid={`candidate-preparing-${item.item_id}`}
                >
                  Preparando el análisis…
                </span>
              ) : null}
              {/* A tooltip (title) never shows on a phone: say out loud why the decision buttons are disabled. */}
              {actionsDisabled && actionsTitle ? (
                <p
                  className="w-full text-xs text-amber-700 sm:w-auto sm:max-w-[16rem]"
                  role="status"
                  data-testid={`actions-blocked-${item.item_id}`}
                >
                  Los botones de decisión están desactivados: {actionsTitle}
                </p>
              ) : null}
            </>
          ) : null}
          {showTechnicalDetails ? (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setExpanded((current) => !current)}
              data-testid={`expand-${item.item_id}`}
              aria-label={expanded ? 'Ocultar detalles técnicos' : 'Mostrar detalles técnicos'}
            >
              {expanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
            </Button>
          ) : null}
        </div>
      </div>

      {showTechnicalDetails && expanded ? (
        <div className="border-t px-4 py-3 text-sm" data-testid={`detail-${item.item_id}`}>
          <p className="mb-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">
            Detalles técnicos
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <span className="font-medium text-muted-foreground">Identificador del elemento:</span>{' '}
              <code className="break-all text-xs">{item.item_id}</code>
            </div>
            {item.row_id ? (
              <div>
                <span className="font-medium text-muted-foreground">Identificador de la fila de revisión:</span>{' '}
                <code className="break-all text-xs">{item.row_id}</code>
              </div>
            ) : null}
            <div>
              <span className="font-medium text-muted-foreground">Tipo de elemento:</span> {itemTypeLabel(item.item_type)}
            </div>
            <div>
              <span className="font-medium text-muted-foreground">Prioridad de revisión del documento:</span> {impactLabel(item.impact_level)}
            </div>
            <div>
              <span className="font-medium text-muted-foreground">Confianza:</span>{' '}
              {confidenceIsMeaningful ? `${(item.confidence * 100).toFixed(1)}%` : 'Sin evaluar'}
            </div>
            <div>
              <span className="font-medium text-muted-foreground">Flujo reanudable:</span>{' '}
              {item.resumable ? 'Sí' : 'No'}
            </div>
            {reason && isBackendEnglishReason(reason) ? (
              <div className="sm:col-span-2">
                <span className="font-medium text-muted-foreground">Motivo original del sistema:</span>{' '}
                <span data-contract-text data-testid={`review-reason-raw-${item.item_id}`}>{reason}</span>
              </div>
            ) : null}
          </div>

          {hasData(item.item_data) ? (
            <div className="mt-4">
              <button
                type="button"
                className="text-sm font-medium text-muted-foreground underline-offset-4 hover:underline"
                onClick={() => setRawOpen((current) => !current)}
              >
                Datos en bruto
              </button>
              {rawOpen ? (
                <pre className="mt-2 max-h-48 overflow-auto rounded bg-muted p-3 text-xs">
                  {JSON.stringify(item.item_data, null, 2)}
                </pre>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
