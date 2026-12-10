/**
 * S5: decide FINDING BY FINDING on a pending analysis review.
 *
 * Every decision is PROVISIONAL reviewer intent appended to a ledger by the authenticated human; it does not approve,
 * reject or trust the analysis (that stays the separate Approve / Reject act on the card) and the API says so
 * (`decision_scope`, `final_approval`). The pins echoed back are the server's own read model: the server re-checks
 * them against the pending review, the live processing authority and the exact candidate before it appends.
 */
"use client";

import { useAuth } from "@clerk/nextjs";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { isAxiosError } from "axios";
import { Fragment, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  deriveCandidateApiV1HitlReviewsReviewRowIdDerivedCandidatePost,
  listReviewFindingsApiV1HitlReviewsReviewRowIdFindingsGet,
  recordFindingDecisionApiV1HitlReviewsReviewRowIdFindingsDecisionsPost,
} from "@/lib/api/generated/hitl-findings/hitl-findings";
import type {
  DerivedCandidateResponse,
  ReviewFindingResponse,
  ReviewFindingsResponse,
} from "@/lib/api/generated/models";
import type { FindingDecisionAction } from "@/lib/api/generated/models/findingDecisionAction";
import { reviewFindingsKey } from "./useReviewCapabilities";
import { FindingEvidenceBadge } from "./FindingEvidenceBadge";
import { REVIEW_COPY, optionalReviewText } from "./review-copy";
import { CompactReviewFindings, type CompactFindingRow, findingSeverityPresentation } from "./CompactReviewFindings";
import { FindingQuote } from "@/components/features/pilot/FindingSourceLine";
import { controlLabel } from "@/lib/pilot-review/epc-controls";
import {
  FINDING_TYPE_LABEL,
  GRAVEDAD_LABEL,
  compareFindings,
  needsDecision,
  normalizeFinding,
  type PilotFinding,
} from "@/lib/pilot-review/findings";
import { reviewAlertApiV1AlertsAlertIdReviewPost, getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey } from "@/lib/api/generated/alerts/alerts";
import { isSelectiveRun } from "@/lib/pilot-review/selective";

/** Present category as an AI-proposed business area, never as a validated classification. */
function findingBusinessArea(finding: ReviewFindingResponse): string {
  const raw = finding.risk.category;
  const code = typeof raw === "string" ? raw.trim().toUpperCase() : "";
  const labels: Record<string, string> = {
    TIME: "Plazo", SCHEDULE: "Plazo",
    COST: "Presupuesto", BUDGET: "Presupuesto",
    SCOPE: "Alcance", QUALITY: "Calidad",
    LEGAL: "Condiciones contractuales", CONTRACTUAL: "Condiciones contractuales",
    PROCUREMENT: "Cadena de suministro", SUPPLY_CHAIN: "Cadena de suministro",
  };
  return labels[code] ?? "Área sin evaluar";
}

const REFUSAL: Record<string, string> = {
  stale_ledger_revision: "Mientras tanto se registró otra decisión. Se ha actualizado la lista; decide de nuevo.",
  stale_or_unbound_candidate:
    "Este análisis ha cambiado o ha sido sustituido. Se ha actualizado la lista; no se ha registrado nada.",
  idempotency_conflict: "Esa solicitud ya se usó con otro contenido. No se ha registrado nada.",
  ledger_guard_refused: "La revisión ya no está pendiente. No se ha registrado nada.",
  reviewer_not_authorized: "Solo un revisor activo de este espacio de trabajo puede registrar decisiones.",
  project_capability_required: "No tienes permiso para registrar decisiones en la revisión de este proyecto.",
  review_unavailable: "Esta revisión ya no está abierta. No se ha registrado nada.",
};

/** Server-authored refusal of a derivation (409 with a code, a message and the blocking findings): shown as said. */
function derivationRefusalFrom(error: unknown): string {
  if (isAxiosError(error)) {
    const detail = (error.response?.data as { detail?: { code?: string; message?: string } } | undefined)?.detail;
    if (detail?.code && REFUSAL[detail.code]) return REFUSAL[detail.code];
    if (detail?.message) return `${detail.message} No se ha creado nada.`;
  }
  return "No se pudo crear la versión corregida. No se ha modificado nada.";
}

function refusalFrom(error: unknown): string {
  if (isAxiosError(error)) {
    const code = (error.response?.data as { detail?: { code?: string } } | undefined)?.detail?.code;
    if (code && REFUSAL[code]) return REFUSAL[code];
  }
  return "No se pudo registrar la decisión.";
}

const needsReason = (action: FindingDecisionAction) => action !== "CONFIRMED";

/** A brief display is not new evidence: the complete model text remains in the disclosure. */
function shortAnalysis(value: unknown): string {
  if (typeof value !== "string") return "";
  const normalized = value.replace(/\s+/g, " ").trim();
  if (normalized.length <= 190) return normalized;
  const firstSentence = normalized.match(/^.{30,190}?[.!?](?=\s|$)/)?.[0];
  if (firstSentence) return firstSentence;
  const lastSpace = normalized.slice(0, 190).lastIndexOf(" ");
  return `${normalized.slice(0, Math.max(100, lastSpace)).trimEnd()}…`;
}

function proposedImpact(value: unknown): string | null {
  const claim = optionalReviewText(value);
  if (claim === null) return null;
  return typeof value === "number" ? `${claim} (unidad o moneda no indicada)` : claim;
}

/** Manual comparison is bound to the reviewer, pinned revision, processing lease and exact finding.
 * Missing pins fail closed; JSON avoids ambiguous string delimiters. No PDF provenance is asserted.
 */
function sourceComparisonIdentity(
  view: ReviewFindingsResponse,
  finding: ReviewFindingResponse,
  scope: { orgId: string | null | undefined; userId: string | null | undefined; reviewRowId: string },
): string | null {
  const ids = [
    scope.orgId, scope.userId, scope.reviewRowId, view.review_row_id,
    view.artifact_id, view.artifact_hash, view.document_revision_id,
    finding.finding_id, finding.source_item_id,
  ];
  const numbers = [view.artifact_version, view.generation, view.fencing_token, finding.ordinal];
  // Match backend UUID fields and lowercase SHA-256 digest without constraining Clerk IDs.
  // Backend UUID accepts canonical hyphenated and compact 32-hex forms, any UUID version.
  const uuidPattern = /^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32})$/i;
  const artifactUuidValid = typeof view.artifact_id === "string" && uuidPattern.test(view.artifact_id);
  const documentRevisionUuidValid = typeof view.document_revision_id === "string" && uuidPattern.test(view.document_revision_id);
  const artifactHashValid = typeof view.artifact_hash === "string" && /^[0-9a-f]{64}$/.test(view.artifact_hash);
  if (
    ids.some((id) => typeof id !== "string" || !id.trim()) ||
    !artifactUuidValid || !documentRevisionUuidValid || !artifactHashValid ||
    numbers.some((value) => typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) ||
    view.artifact_version < 1 ||
    view.review_row_id !== scope.reviewRowId
  ) return null;
  return JSON.stringify([...ids, ...numbers, finding.risk.source_quote_status, finding.risk.source_quote]);
}

/** A verified literal in analyzed text is not certification of the original PDF. */
function hasVerifiedLiteralSource(finding: ReviewFindingResponse): boolean {
  return finding.risk.source_quote_status === "VERIFIED" &&
    typeof finding.risk.source_quote === "string" &&
    finding.risk.source_quote.trim().length > 0;
}

/** A historical reviewer decision is not proof of current source integrity.
 * Never present a stale CONFIRMED as eligible for a separate final decision.
 * This is only the *UI* predicate: the backend remains the final authority.
 */
function isSourceEligibleConfirmation(
  view: ReviewFindingsResponse,
  finding: ReviewFindingResponse,
  scope: { orgId: string | null | undefined; userId: string | null | undefined; reviewRowId: string },
): boolean {
  return finding.current?.action === "CONFIRMED" &&
    sourceComparisonIdentity(view, finding, scope) !== null &&
    hasVerifiedLiteralSource(finding);
}

function newKey(): string {
  const bytes = new Uint8Array(16);
  globalThis.crypto.getRandomValues(bytes);
  return `finding-${Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("")}`;
}

type Draft = { action: FindingDecisionAction; reason: string; proposedText: string; key: string };
type PendingSubmission = {
  view: ReviewFindingsResponse;
  finding: ReviewFindingResponse;
  draft: Draft;
};

/**
 * Where in the contract a finding comes from, kept apart from the generated description above it: the clause label the analysis
 * assigned and the contract text it rests on. The quote is shown only when the server verified it verbatim against the document;
 * otherwise the reviewer is told there is none and why, never a paraphrase presented as a citation.
 */
function ContractTrace({ ordinal, risk, showBadge = true }: {
  ordinal: number; risk: Record<string, unknown>; showBadge?: boolean;
}) {
  const clause = typeof risk.clause_ref === "string" ? risk.clause_ref.trim() : "";
  const quote = typeof risk.source_quote === "string" ? risk.source_quote.trim() : "";
  const verified = risk.source_quote_status === "VERIFIED" && quote.length > 0;
  return (
    <div className="mt-2 rounded border border-dashed p-2 text-xs" data-testid={`finding-trace-${ordinal}`}>
      <p data-testid={`finding-clause-${ordinal}`}>
        <span className="font-medium">Referencia contractual:</span> {clause || "No indicada"}
      </p>
      {showBadge ? (
        <div className="mt-1" data-testid={`finding-original-location-${ordinal}`}>
          <FindingEvidenceBadge testId={`finding-evidence-badge-${ordinal}`} exact={verified}
            pdfStatus={risk.original_pdf_quote_status}
            pageStatus={risk.page_verification_status} page={risk.page_number} locator={risk.source_locator} />
        </div>
      ) : null}
      {verified ? (
        <blockquote className="mt-1 border-l-2 pl-2 italic" data-testid={`finding-quote-${ordinal}`}>{quote}</blockquote>
      ) : null}
    </div>
  );
}

/** A global-review finding that is shown by default: it needs a decision (ADR-034) or already carries one. */
function isShownByDefault(finding: PilotFinding): boolean {
  return finding.decision !== null || needsDecision(finding);
}

/** `alert_id` (alerts UUIDv5) of a HITL finding of a B1 run; absent on legacy findings. */
function alertIdOf(finding: ReviewFindingResponse): string | null {
  const value = (finding as unknown as { alert_id?: unknown }).alert_id;
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

export function ReviewFindingsPanel({ reviewRowId, onReadinessChange, onScopeChange, selectiveItem = false, projectId, documentId }: {
  reviewRowId: string;
  onReadinessChange?: (ready: boolean) => void;
  /** B1: true when every finding is decided on its own and there is no whole-analysis approval. */
  onScopeChange?: (selective: boolean) => void;
  /** The queue item says `review_mode=SELECTIVE_PER_FINDING`: B1 wording before and while the findings load. */
  selectiveItem?: boolean;
  /** With the document, lets each finding open the PDF on its page. */
  projectId?: string;
  documentId?: string | null;
}) {
  const { orgId, userId, isLoaded } = useAuth();
  const queryClient = useQueryClient();
  const queryKey = reviewFindingsKey(orgId, userId, reviewRowId);
  const query = useQuery({
    queryKey,
    queryFn: ({ signal }) => listReviewFindingsApiV1HitlReviewsReviewRowIdFindingsGet(reviewRowId, signal),
    enabled: Boolean(isLoaded && userId),
    retry: false,
    staleTime: 0,
  });
  // S5-02 (advisory): the capabilities ride on this same read; the server re-validates every action anyway.
  const mayReview = query.data?.capabilities?.review_finding !== false;
  // Revoke all manual comparisons when a candidate moves, including A -> B -> A.
  const currentCandidateKey = query.data
    ? JSON.stringify([
        orgId, userId, reviewRowId, query.data.review_row_id,
        query.data.artifact_id, query.data.artifact_version, query.data.artifact_hash,
        query.data.document_revision_id, query.data.generation, query.data.fencing_token,
      ])
    : null;
  const [drafts, setDrafts] = useState<Record<number, Draft | undefined>>({});
  // A manual source-to-claim comparison is needed for quoted findings, keyed to the exact candidate.
  // This checkbox does not certify a source or authorize a server decision.
  const [sourceReviewed, setSourceReviewed] = useState<Record<string, boolean>>({});
  // Unknown outcomes must be retried with the exact same body (including CAS pins).
  // A definitive conflict, identity switch, or explicit action change starts a new operation.
  const pendingConfirmations = useRef<Record<number, PendingSubmission | undefined>>({});
  const pendingDraftSubmissions = useRef<Record<number, PendingSubmission | undefined>>({});
  useEffect(() => {
    pendingConfirmations.current = {};
    pendingDraftSubmissions.current = {};
    setDrafts({});
    setSourceReviewed({});
    setRefusal(null);
    setRecorded({});
  }, [reviewRowId, orgId, userId, currentCandidateKey, query.isError]);
  const [refusal, setRefusal] = useState<string | null>(null);
  // Receipt of a decision the server accepted in this session, keyed by finding_id, so the
  // reviewer sees it registered and does not click again. Never shown for a refused request.
  const [recorded, setRecorded] = useState<Record<string, FindingDecisionAction | undefined>>({});
  const [confirmingDerive, setConfirmingDerive] = useState(false);
  const [derived, setDerived] = useState<DerivedCandidateResponse | null>(null);
  const [deriveRefusal, setDeriveRefusal] = useState<string | null>(null);

  // Vn+1 is derived from the candidate and ledger head the SERVER reports now, never from values held by the screen.
  const derive = useMutation({
    mutationFn: (view: ReviewFindingsResponse) =>
      deriveCandidateApiV1HitlReviewsReviewRowIdDerivedCandidatePost(reviewRowId, {
        source_artifact_hash: view.artifact_hash,
        expected_ledger_revision: view.ledger_revision,
      }),
    onSuccess: (result) => {
      setDeriveRefusal(null);
      setConfirmingDerive(false);
      setDerived(result);
      void queryClient.invalidateQueries({ queryKey });
    },
    onError: (error) => {
      setDeriveRefusal(derivationRefusalFrom(error));
      setConfirmingDerive(false);
      void queryClient.invalidateQueries({ queryKey });
    },
  });

  // B1: the only decision path is POST /alerts/{alert_id}/review (no-procede requires a reason). The join between the
  // HITL finding and the alert is the `alert_id` the findings list carries, never position or title.
  const selective = isSelectiveRun(query.data);
  // Wording only: the queue item already says B1 before the findings arrive (or when they fail to load).
  const b1Text = selective || selectiveItem;
  const record = useMutation({
    mutationFn: async ({ view, finding, draft }: { view: ReviewFindingsResponse; finding: ReviewFindingResponse; draft: Draft }) => {
      if (selective) {
        const alertId = alertIdOf(finding);
        if (!alertId) throw new Error("finding_without_alert_id");
        await reviewAlertApiV1AlertsAlertIdReviewPost(alertId, {
          decision: draft.action === "CONFIRMED" ? "approve" : "reject",
          comment: draft.action === "CONFIRMED" ? "" : draft.reason.trim(),
        });
        if (projectId) {
          await queryClient.invalidateQueries({
            queryKey: getListProjectAlertsApiV1AlertsProjectsProjectIdGetQueryKey(projectId),
          });
        }
        return { event_id: alertId, ledger_revision: view.ledger_revision, replayed: false };
      }
      return recordFindingDecisionApiV1HitlReviewsReviewRowIdFindingsDecisionsPost(reviewRowId, {
        artifact_id: view.artifact_id,
        artifact_version: view.artifact_version,
        artifact_hash: view.artifact_hash,
        document_revision_id: view.document_revision_id,
        generation: view.generation,
        fencing_token: view.fencing_token,
        source_item_id: finding.source_item_id,
        ordinal: finding.ordinal,
        action: draft.action,
        expected_ledger_revision: view.ledger_revision,
        idempotency_key: draft.key,
        reason: needsReason(draft.action) ? draft.reason.trim() : null,
        proposed_text: draft.action === "CORRECTION_PROPOSED" ? draft.proposedText.trim() : null,
      });
    },
    onSuccess: (_receipt, { view, finding, draft }) => {
      const comparedKey = sourceComparisonIdentity(view, finding, { orgId, userId, reviewRowId });
      if (comparedKey) setSourceReviewed((current) => ({ ...current, [comparedKey]: false }));
      delete pendingConfirmations.current[finding.ordinal];
      delete pendingDraftSubmissions.current[finding.ordinal];
      setRefusal(null);
      setDrafts((current) => ({ ...current, [finding.ordinal]: undefined }));
      setRecorded((current) => ({ ...current, [finding.finding_id]: draft.action }));
      void queryClient.invalidateQueries({ queryKey });
    },
    onError: (error, { finding }) => {
      setRecorded((current) => ({ ...current, [finding.finding_id]: undefined }));
      const detail = isAxiosError(error)
        ? (error.response?.data as { detail?: { code?: string } } | undefined)?.detail
        : undefined;
      // These explicit server rejections establish that the old candidate/CAS cannot be
      // replayed. An ambiguous timeout must retain its original request for safe retry.
      if (detail?.code && [
        "stale_ledger_revision", "stale_or_unbound_candidate",
        "idempotency_conflict", "ledger_guard_refused",
      ].includes(detail.code)) {
        delete pendingConfirmations.current[finding.ordinal];
        delete pendingDraftSubmissions.current[finding.ordinal];
        setDrafts((current) => {
          const previous = current[finding.ordinal];
          return previous ? { ...current, [finding.ordinal]: { ...previous, key: newKey() } } : current;
        });
      }
      setRefusal(refusalFrom(error));
      void queryClient.invalidateQueries({ queryKey });
    },
  });

  // Fail closed on every confirmed finding's source identity and literal evidence,
  // even if the read model carries a historical CONFIRMED. Never rewrite the ledger.
  // Backend reconciliation is a separate final-promotion guard.
  const readyForFinalApproval = Boolean(
    isLoaded &&
    userId &&
    query.isSuccess &&
    !query.isError &&
    !query.isFetching &&
    !record.isPending &&
    query.data &&
    query.data.findings.length > 0 &&
    query.data.findings.every((finding) =>
      isSourceEligibleConfirmation(query.data, finding, { orgId, userId, reviewRowId }),
    ),
  );
  useEffect(() => {
    onReadinessChange?.(readyForFinalApproval);
  }, [readyForFinalApproval, onReadinessChange]);
  useEffect(() => {
    onScopeChange?.(selective);
  }, [selective, onScopeChange]);

  if (!isLoaded || !userId || query.isLoading) {
    return <p className="mt-3 text-sm text-muted-foreground" role="status" data-testid={`review-findings-loading-${reviewRowId}`}>{b1Text ? "Cargando los hallazgos de esta revisión…" : "Cargando los hallazgos individuales antes de la aprobación final…"}</p>;
  }
  if (query.isError || !query.data) {
    return (
      <div className="mt-3 rounded border border-destructive/40 p-3 text-sm" role="alert" data-testid={`review-findings-error-${reviewRowId}`}>
        <p>{b1Text
          ? "No se han podido cargar los hallazgos de esta versión. No registres decisiones hasta que estén disponibles. Reintenta la carga; si persiste, contacta con soporte."
          : "No se pueden cargar los hallazgos de esta revisión. El análisis puede haber cambiado o no estar accesible. La aprobación final no está disponible; solicita al administrador que compruebe la revisión y su fuente."}</p>
        <Button size="sm" variant="outline" className="mt-2" onClick={() => void query.refetch()}>Reintentar la carga de hallazgos</Button>
      </div>
    );
  }
  const view = query.data;
  const coverageNotices = selective ? view.findings.filter((finding) =>
    finding.risk.finding_type === "COBERTURA" &&
    (finding.risk.coverage_notice as { status?: unknown } | undefined)?.status === "NOT_EXAMINED"
  ) : [];
  const noticeIds = new Set(coverageNotices.map((finding) => finding.finding_id));
  const contractualFindings = view.findings.filter((finding) => !noticeIds.has(finding.finding_id));
  // A DISMISSED / CORRECTION_PROPOSED decision cannot be approved "as is": it calls for the derived candidate Vn+1.
  // B1 runs have no derived candidate: a dismissal simply decides that finding.
  const needsDerivation = !selective && view.findings.some(
    (finding) => finding.current?.action === "DISMISSED" || finding.current?.action === "CORRECTION_PROPOSED",
  );

  // Global-review findings (control, type, "qué pedir") are ordered by severity, then EPC control, and only
  // those that need a decision are shown by default. Legacy findings keep the business-area grouping.
  const pilotById = new Map(contractualFindings.map((finding) => [finding.finding_id, normalizeFinding(finding)]));
  const globalReview = [...pilotById.values()].some((finding) => finding.isGlobalReview);
  const orderedFindings = globalReview
    ? [...contractualFindings].sort((a, b) => compareFindings(pilotById.get(a.finding_id)!, pilotById.get(b.finding_id)!))
    : [...contractualFindings].sort((a, b) =>
      findingBusinessArea(a).localeCompare(findingBusinessArea(b)) || a.ordinal - b.ordinal,
    );
  // Decision-required findings come first. The rest are never hidden: while the server still counts every finding
  // for the final approval, they sit in a collapsed section (true selective approval depends on backend B1).
  const groupedFindings = globalReview
    ? orderedFindings.filter((finding) => isShownByDefault(pilotById.get(finding.finding_id)!))
    : orderedFindings;
  const otherFindings = globalReview
    ? orderedFindings.filter((finding) => !isShownByDefault(pilotById.get(finding.finding_id)!))
    : [];
  const hiddenCount = otherFindings.length;
  const groupLabel = (finding: ReviewFindingResponse): string => {
    if (!globalReview) return findingBusinessArea(finding);
    const severity = pilotById.get(finding.finding_id)!.severity;
    return severity ? `Gravedad ${GRAVEDAD_LABEL[severity].toLowerCase()}` : "Gravedad sin evaluar";
  };
  const recordedConfirmations = contractualFindings.filter(
    (finding) => finding.current?.action === "CONFIRMED",
  ).length;
  const sourceEligibleConfirmations = contractualFindings.filter(
    (finding) => isSourceEligibleConfirmation(view, finding, { orgId, userId, reviewRowId }),
  ).length;

  // Presentation only. Readiness, identity and mutation gates above always use every finding.
  const compactRows: CompactFindingRow[] = groupedFindings.length >= 20 ? groupedFindings.map((finding) => {
    const action = finding.current?.action;
    const stale = action === "CONFIRMED" &&
      !isSourceEligibleConfirmation(view, finding, { orgId, userId, reviewRowId });
    return {
      finding,
      title: String(finding.risk.title ?? `Hallazgo ${finding.ordinal + 1}`),
      area: globalReview ? controlLabel(pilotById.get(finding.finding_id)!.controlId) : findingBusinessArea(finding),
      severity: findingSeverityPresentation(finding.risk),
      decision: stale ? "CONFIRMATION_INVALID" : action ?? "PENDING",
      decisionLabel: stale ? "Confirmación anterior: evidencia incompleta; aprobación final bloqueada"
        : action ? REVIEW_COPY.actions[action].state : REVIEW_COPY.undecided,
      exact: hasVerifiedLiteralSource(finding),
    };
  }) : [];

  const renderFinding = (
    finding: ReviewFindingResponse,
    index: number,
    compact = false,
    list: readonly ReviewFindingResponse[] = groupedFindings,
  ) => {
    const draft = drafts[finding.ordinal];
    const title = String(finding.risk.title ?? `Hallazgo ${finding.ordinal + 1}`);
    const accessibleFinding = `Hallazgo ${finding.ordinal + 1}: ${title}`;
    const brief = shortAnalysis(finding.risk.description);
    const consequence = [finding.risk.consequences, finding.risk.consequence].map(optionalReviewText).find(Boolean);
    // RiskItem.impact is a legacy severity label: do not report it as quantified business impact.
    const financialImpact = proposedImpact(finding.risk.financial_impact);
    const scheduleImpact = proposedImpact(finding.risk.schedule_impact);
    const sourceComparisonKey = sourceComparisonIdentity(view, finding, { orgId, userId, reviewRowId });
    const quotedSource = hasVerifiedLiteralSource(finding);
    const sourceWasReviewed = sourceComparisonKey !== null && sourceReviewed[sourceComparisonKey] === true;
    // Never confirm from stale cached data during an in-flight refetch.
    const mayConfirmFinding = sourceComparisonKey !== null && !query.isFetching &&
      quotedSource && sourceWasReviewed;
    const suggestion = [finding.risk.mitigation_suggestion, finding.risk.recommended_action, finding.risk.mitigation]
      .map(optionalReviewText).find((value): value is string => value !== null);
    const severity = findingSeverityPresentation(finding.risk);
    const valid =
      draft !== undefined &&
      (!needsReason(draft.action) || draft.reason.trim().length > 0) &&
      (draft.action !== "CORRECTION_PROPOSED" || draft.proposedText.trim().length > 0);
    // Show the receipt only while the read model has not contradicted it.
    const recordedAction = recorded[finding.finding_id];
    const justRecorded = recordedAction &&
      (finding.current?.action === recordedAction || (query.isFetching && !finding.current)) &&
      (recordedAction !== "CONFIRMED" || !finding.current ||
        isSourceEligibleConfirmation(view, finding, { orgId, userId, reviewRowId }))
      ? recordedAction : null;
    const area = groupLabel(finding);
    const newArea = !compact && (index === 0 || groupLabel(list[index - 1]) !== area);
    const pilot = pilotById.get(finding.finding_id)!;
    return (
      <Fragment key={finding.finding_id}>
        {newArea ? (
          <li role="presentation" className="pt-2">
            <h3 className="font-semibold">{area}</h3>
            <p className="text-xs text-muted-foreground">
              {globalReview ? "Gravedad propuesta por la IA, aún sin confirmar." : "Área de negocio propuesta por la IA, aún sin validar."}
            </p>
          </li>
        ) : null}
        <li className="rounded border bg-background p-2" data-testid={ `finding-${finding.ordinal}` }>
        {!compact ? <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{title}</span>
          <Badge variant="outline">{severity.label}</Badge>
          {finding.current ? (
            <Badge
              data-testid={`finding-current-${finding.ordinal}`}
              className={finding.current.action === "CONFIRMED" &&
                isSourceEligibleConfirmation(view, finding, { orgId, userId, reviewRowId })
                ? "bg-emerald-600 text-white hover:bg-emerald-600" : undefined}
            >
              {finding.current.action === "CONFIRMED"
                ? isSourceEligibleConfirmation(view, finding, { orgId, userId, reviewRowId })
                  ? REVIEW_COPY.actions.CONFIRMED.state
                  : "Confirmación anterior: evidencia incompleta; aprobación final bloqueada"
                : REVIEW_COPY.actions[finding.current.action].state}
            </Badge>
          ) : (
            <Badge variant="outline" data-testid={`finding-current-${finding.ordinal}`}>
              {REVIEW_COPY.undecided}
            </Badge>
          )}
        </div> : null}
        {justRecorded ? (
          <p
            role="status"
            className="mt-2 rounded border border-emerald-500 bg-emerald-50 px-2 py-1 text-sm font-medium text-emerald-800"
            data-testid={`finding-recorded-${finding.ordinal}`}
          >
            {REVIEW_COPY.actions[justRecorded].state} ✓
          </p>
        ) : null}
        {pilot.isGlobalReview ? (
          <div className="mt-2 space-y-2" data-testid={`finding-pilot-${finding.ordinal}`}>
            <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              {pilot.type ? <Badge variant="secondary">{FINDING_TYPE_LABEL[pilot.type]}</Badge> : null}
              <span data-testid={`finding-control-${finding.ordinal}`}>{controlLabel(pilot.controlId)}</span>
            </p>
            {pilot.ask ? (
              <p className="text-sm" data-testid={`finding-ask-${finding.ordinal}`}>
                <span className="font-semibold">Qué pedir: </span>{pilot.ask}
              </p>
            ) : null}
            {projectId ? pilot.quotes.map((quote, index) => (
              <FindingQuote key={`${finding.finding_id}-q${index}`} projectId={projectId} documentId={documentId ?? null}
                findingId={finding.finding_id} quoteIndex={index} quote={quote} testId={`finding-pilot-quote-${finding.ordinal}-${index}`} />
            )) : null}
          </div>
        ) : null}
        {brief ? (
          <p className="mt-2 text-sm text-foreground" data-testid={`finding-brief-${finding.ordinal}`}>
            {brief}
          </p>
        ) : null}
        {consequence ? <p className="mt-2 text-sm" data-testid={`finding-consequences-${finding.ordinal}`}>
          <span className="font-medium">Consecuencias (estimación de IA): </span>{consequence}
        </p> : null}
        {financialImpact || scheduleImpact ? <div className="mt-1 space-y-1 text-sm" data-testid={`finding-impact-${finding.ordinal}`}>
          {financialImpact ? <p data-testid={`finding-financial-impact-${finding.ordinal}`}>
            <span className="font-medium">Impacto financiero (estimación de IA): </span>{financialImpact}
          </p> : null}
          {scheduleImpact ? <p data-testid={`finding-schedule-impact-${finding.ordinal}`}>
            <span className="font-medium">Impacto en plazo (estimación de IA): </span>{scheduleImpact}
          </p> : null}
        </div> : null}
        {suggestion ? <p className="mt-2 text-sm" data-testid={`finding-action-summary-${finding.ordinal}`}>
          <span className="font-medium">Acción sugerida: </span>{shortAnalysis(suggestion)}
        </p> : null}
        <details className="mt-2 rounded border border-dashed p-2" data-testid={`finding-evidence-${finding.ordinal}`}>
          <summary className="cursor-pointer text-sm font-medium" aria-label={`Ver cita y explicación de la IA — ${accessibleFinding}`}>Ver cita y explicación de la IA</summary>
          {finding.risk.description ? (
            <p className="mt-2 whitespace-pre-wrap text-muted-foreground" data-testid={`finding-description-${finding.ordinal}`}>
              <span className="mr-1 text-xs font-medium uppercase tracking-wide">Análisis (generado por IA):</span>{" "}
              {String(finding.risk.description)}
            </p>
          ) : null}
          {typeof suggestion === "string" && shortAnalysis(suggestion) !== suggestion.trim() ? (
            <p className="mt-2 whitespace-pre-wrap text-muted-foreground" data-testid={`finding-action-detail-${finding.ordinal}`}>
              <span className="font-medium">Acción sugerida completa: </span>{suggestion}
            </p>
          ) : null}
        </details>
        <div className="mt-2" data-testid={`finding-source-comparison-${finding.ordinal}`}>
          <ContractTrace ordinal={finding.ordinal} risk={finding.risk} showBadge={!compact} />
          {quotedSource ? (
            <div className="mt-2 space-y-2 text-xs">
              <label className="flex cursor-pointer items-start gap-2">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={sourceWasReviewed}
                  disabled={sourceComparisonKey === null || query.isFetching}
                  onChange={(event) => {
                    if (!sourceComparisonKey || query.isFetching) return;
                    setSourceReviewed((current) => ({ ...current, [sourceComparisonKey]: event.target.checked }));
                  }}
                  data-testid={`finding-source-reviewed-${finding.ordinal}`}
                  aria-label={`Cita de origen comparada — ${accessibleFinding}`}
                />
                He comparado la interpretación de la IA con la cita literal visible.
              </label>
            </div>
          ) : null}
          {!sourceComparisonKey ? (
            <p role="alert" className="mt-1 text-xs text-destructive" data-testid={`finding-invalid-source-${finding.ordinal}`}>
              No se ha podido comprobar la identidad de la fuente o del revisor. La confirmación permanece bloqueada.
            </p>
          ) : null}
        </div>
        {finding.current?.reason ? (
          <p className="mt-1 text-xs">Motivo: {finding.current.reason}</p>
        ) : null}
        {finding.current?.proposed_text ? (
          <p className="mt-1 text-xs">Texto propuesto: {finding.current.proposed_text}</p>
        ) : null}
        {finding.history.length > 1 ? (
          <p className="mt-1 text-xs text-muted-foreground">
            {finding.history.length} decisiones registradas; prevalece la última.
          </p>
        ) : null}
        <div className="mt-2 flex flex-wrap gap-2">
          {(Object.keys(REVIEW_COPY.actions) as FindingDecisionAction[])
            .filter((action) => !selective || action === "CONFIRMED" || action === "DISMISSED")
            .map((action) => (
            <Button
              key={action}
              size="sm"
              variant={draft?.action === action ? "default" : "outline"}
              disabled={record.isPending || query.isFetching || !mayReview || (action === "CONFIRMED" && !mayConfirmFinding)}
              title={action === "CONFIRMED" && !mayConfirmFinding ? "Para confirmar, hace falta una cita literal comprobada, la identidad de la fuente y tu comparación. Puedes pedir información o corregir." : undefined}
              data-testid={`finding-action-${finding.ordinal}-${action}`}
              aria-label={`${REVIEW_COPY.actions[action].button} — ${accessibleFinding}`}
              onClick={() => {
                setRefusal(null);
                if (action === "CONFIRMED") {
                  if (!mayConfirmFinding || !query.isSuccess) return;
                  const previous = pendingConfirmations.current[finding.ordinal];
                  // The same revision may have been refreshed after a lost response.
                  // Replay the exact original request; clear only on success or a
                  // definitive conflict response from the server.
                  const attempt: { view: ReviewFindingsResponse; finding: ReviewFindingResponse; draft: Draft } = previous &&
                    previous.view.review_row_id === reviewRowId &&
                    previous.view.artifact_id === view.artifact_id &&
                    previous.view.artifact_version === view.artifact_version &&
                    previous.view.artifact_hash === view.artifact_hash &&
                    previous.view.document_revision_id === view.document_revision_id &&
                    previous.view.generation === view.generation &&
                    previous.view.fencing_token === view.fencing_token &&
                    previous.finding.finding_id === finding.finding_id
                    ? previous
                    : { view, finding, draft: { action, reason: "", proposedText: "", key: newKey() } };
                  pendingConfirmations.current[finding.ordinal] = attempt;
                  record.mutate(attempt);
                } else {
                  delete pendingConfirmations.current[finding.ordinal];
                  delete pendingDraftSubmissions.current[finding.ordinal];
                  setDrafts((current) => ({
                    ...current,
                    [finding.ordinal]: { action, reason: "", proposedText: "", key: newKey() },
                  }));
                }
              }}
            >
              {REVIEW_COPY.actions[action].button}
            </Button>
          ))}
        </div>
        {draft ? (
          <div className="mt-2 space-y-2">
            <label className="block text-xs font-medium" htmlFor={`finding-reason-${finding.ordinal}`}>
              Motivo ({REVIEW_COPY.actions[draft.action].button})
            </label>
            <textarea
              id={`finding-reason-${finding.ordinal}`}
              data-testid={`finding-reason-${finding.ordinal}`}
              className="w-full rounded border bg-background p-2"
              rows={2}
              aria-label={`Motivo de ${REVIEW_COPY.actions[draft.action].button} — ${accessibleFinding}`}
              value={draft.reason}
              disabled={record.isPending}
              onChange={(event) => {
                const wasPending = Boolean(pendingDraftSubmissions.current[finding.ordinal]);
                delete pendingDraftSubmissions.current[finding.ordinal];
                setDrafts((current) => ({
                  ...current,
                  [finding.ordinal]: {
                    ...draft,
                    reason: event.target.value,
                    key: wasPending ? newKey() : draft.key,
                  },
                }));
              }}
            />
            {draft.action === "CORRECTION_PROPOSED" ? (
              <>
                <label className="block text-xs font-medium" htmlFor={`finding-text-${finding.ordinal}`}>
                  Texto de sustitución propuesto
                </label>
                <textarea
                  id={`finding-text-${finding.ordinal}`}
                  data-testid={`finding-text-${finding.ordinal}`}
                  className="w-full rounded border bg-background p-2"
                  rows={2}
                  aria-label={`Texto de sustitución propuesto — ${accessibleFinding}`}
                  value={draft.proposedText}
                  disabled={record.isPending}
                  onChange={(event) => {
                    const wasPending = Boolean(pendingDraftSubmissions.current[finding.ordinal]);
                    delete pendingDraftSubmissions.current[finding.ordinal];
                    setDrafts((current) => ({
                      ...current,
                      [finding.ordinal]: {
                        ...draft,
                        proposedText: event.target.value,
                        key: wasPending ? newKey() : draft.key,
                      },
                    }));
                  }}
                />
              </>
            ) : null}
            <Button
              size="sm"
              disabled={!valid || record.isPending}
              data-testid={`finding-submit-${finding.ordinal}`}
              aria-label={`${REVIEW_COPY.saveDecision} — ${accessibleFinding}`}
              onClick={() => {
                // A background refetch may have advanced the visible ledger after an
                // ambiguous response. Replaying with new CAS but old key is invalid.
                const previous = pendingDraftSubmissions.current[finding.ordinal];
                const attempt: PendingSubmission = previous &&
                  previous.view.review_row_id === reviewRowId &&
                  previous.draft.key === draft.key &&
                  previous.draft.action === draft.action &&
                  previous.draft.reason === draft.reason &&
                  previous.draft.proposedText === draft.proposedText
                  ? previous : { view, finding, draft };
                pendingDraftSubmissions.current[finding.ordinal] = attempt;
                record.mutate(attempt);
              }}
            >
              {REVIEW_COPY.saveDecision}
            </Button>
          </div>
        ) : null}
        </li>
      </Fragment>
    );

  };

  return (
    <section
      className="mt-3 rounded-md border bg-muted/30 p-3 text-sm"
      data-testid={`review-findings-${reviewRowId}`}
      aria-label="Hallazgos de este análisis"
    >
      <p className="font-medium">
        {contractualFindings.length} hallazgo{contractualFindings.length === 1 ? "" : "s"} en este análisis
      </p>
      {globalReview ? (
        <div className="mt-1 text-xs" data-testid={`review-findings-focus-${reviewRowId}`}>
          {hiddenCount > 0 ? (
            <p>
              {selective
                ? `${groupedFindings.length} hallazgos requieren tu decisión: riesgos críticos, discrepancias o citas sin verificar. Revisa primero estos casos.`
                : `Primero, los ${groupedFindings.length} que requieren tu decisión (críticos, discrepancias y citas sin verificar).`}
              {selective
                ? `Hay otros ${hiddenCount} con decisión ya tomada o sin decisión pendiente: los encontrarás debajo, en «Otros hallazgos».`
                : `Los otros ${hiddenCount} cuentan hoy para la aprobación final, según la versión actual del servidor: los encontrarás debajo, en «Otros hallazgos».`}
            </p>
          ) : null}
        </div>
      ) : null}
      <p className="mt-1 text-xs text-muted-foreground" data-testid={`review-findings-scope-${reviewRowId}`}>
        {selective
          ? "Confirma o marca «No procede» en cada hallazgo que requiera tu decisión. Las decisiones quedan registradas individualmente. No se aprueba el contrato desde esta pantalla."
          : "Revisa cada hallazgo por separado. Tus decisiones se registran aquí; la aprobación del análisis es una acción independiente al final de la revisión."}
      </p>
      <p className="mt-2 text-xs font-medium" role="status" data-testid={`review-findings-progress-${reviewRowId}`}>
        {recordedConfirmations}/{contractualFindings.length} confirmados.
        {" "}{selective
          ? `${sourceEligibleConfirmations} de ${contractualFindings.length} hallazgos con evidencia que permite confirmar, según el sistema.`
          : `${sourceEligibleConfirmations}/${contractualFindings.length} con evidencia válida para confirmar.`}
        {selective ? null : readyForFinalApproval ? " Listo para las comprobaciones de aprobación final." : " Aprobación final bloqueada: faltan decisiones válidas o evidencia, o debes generar una versión corregida."}
      </p>
      <p role="note" className="mt-2 text-xs text-muted-foreground" data-testid="finding-interpretation-warning">{REVIEW_COPY.warning}</p>
      {contractualFindings.length === 0 && coverageNotices.length === 0 ? (
        <p className="mt-2 text-muted-foreground" data-testid={`review-findings-empty-${reviewRowId}`}>
          {selective
            ? "No hay decisiones obligatorias pendientes en esta versión. Los demás hallazgos siguen disponibles; no implica que todos estén validados."
            : "No hay hallazgos individuales en esta versión. La aprobación final permanece bloqueada hasta comprobar el análisis y su cobertura."}
        </p>
      ) : null}
      {!mayReview ? (
        <p className="mt-2 text-xs text-muted-foreground" data-testid={`review-findings-readonly-${reviewRowId}`}>
          Puedes leer estos hallazgos, pero no tienes permiso para registrar decisiones en este proyecto.
        </p>
      ) : null}
      {refusal ? (
        <p role="alert" className="mt-2 text-destructive" data-testid={`review-findings-refused-${reviewRowId}`}>
          {refusal}
        </p>
      ) : null}
      {coverageNotices.map((finding) => {
        const acknowledged = finding.current?.action === "CONFIRMED" || recorded[finding.finding_id] === "CONFIRMED";
        return (
          <div key={finding.finding_id} className="mt-3 rounded border border-warning/40 bg-warning/10 p-3" data-testid="coverage-review-notice">
            <p className="font-semibold">Cobertura pendiente de revisión manual</p>
            <p>{String(finding.risk.description ?? "")}</p>
            <p className="mt-1 text-xs">Reconocer este aviso no confirma un hallazgo ni acredita que las páginas se hayan examinado.</p>
            {acknowledged ? <p role="status" className="mt-2 font-medium">Aviso reconocido; cobertura sigue pendiente.</p> : (
              <Button size="sm" variant="outline" className="mt-2"
                disabled={!mayReview || view.capabilities?.approve_candidate === false || !alertIdOf(finding) || record.isPending || query.isFetching || !query.isSuccess}
                onClick={() => record.mutate({ view, finding, draft: { action: "CONFIRMED", reason: "", proposedText: "", key: newKey() } })}>
                Reconocer cobertura pendiente
              </Button>
            )}
          </div>
        );
      })}
      {groupedFindings.length >= 20 ? (
        <CompactReviewFindings
          key={currentCandidateKey ?? reviewRowId}
          rows={compactRows}
          areaLabel={globalReview ? "Control" : "Área"}
          renderDetail={(finding) => renderFinding(finding, 0, true)}
        />
      ) : (
        <ul className="mt-2 space-y-3">
          {groupedFindings.map((finding, index) => renderFinding(finding, index))}
        </ul>
      )}
      {hiddenCount > 0 ? (
        <details className="mt-3 rounded border p-2" data-testid={`review-findings-others-${reviewRowId}`}>
          <summary className="cursor-pointer text-sm font-medium">
            {selective ? "Otros hallazgos" : "Otros hallazgos (requeridos por la versión actual del servidor)"} · {hiddenCount}
          </summary>
          <ul className="mt-2 space-y-3">
            {otherFindings.map((finding, index) => renderFinding(finding, index, false, otherFindings))}
          </ul>
        </details>
      ) : null}
      {derived ? (
        <div className="mt-3 rounded border border-emerald-500 p-2" role="status" data-testid={`derived-result-${reviewRowId}`}>
          <p className="font-medium">
            {derived.replayed ? "Versión corregida ya creada" : "Versión corregida creada"}: versión{" "}
            {derived.derived_artifact_version} (pendiente de revisión)
          </p>
          <p className="mt-1 text-xs" data-testid={`derived-counts-${reviewRowId}`}>
            Conservados {derived.retained}, excluidos {derived.excluded}, corregidos {derived.corrected}. Deriva de la versión{" "}
            {derived.source_artifact_version}, en la revisión de decisiones {derived.source_ledger_revision}.
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            No se ha aprobado ni dado por fiable nada y no se ha calculado ningún índice. La nueva versión empieza con todos los hallazgos
            sin decidir: revísala de nuevo y luego apruébala o recházala como una decisión aparte.
          </p>
        </div>
      ) : null}
      {deriveRefusal ? (
        <p role="alert" className="mt-2 text-destructive" data-testid={`derive-refused-${reviewRowId}`}>
          {deriveRefusal}
        </p>
      ) : null}
      {needsDerivation && !derived && mayReview ? (
        <div className="mt-3 rounded border border-dashed p-2" data-testid={`derive-panel-${reviewRowId}`}>
          <p className="text-xs text-muted-foreground">
            Has descartado o corregido al menos un hallazgo. El análisis no se puede aprobar tal como está: crea una nueva
            versión propuesta que deje fuera los hallazgos descartados y aplique tus correcciones.
          </p>
          {confirmingDerive ? (
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <span className="text-xs">
                Esto crea una nueva versión pendiente de revisión. No aprueba nada y tus decisiones actuales no se trasladan.
              </span>
              <Button
                size="sm"
                className="h-auto max-w-full whitespace-normal py-2 text-left"
                disabled={derive.isPending}
                data-testid={`derive-confirm-${reviewRowId}`}
                onClick={() => derive.mutate(view)}
              >
                Confirmar creación de versión corregida
              </Button>
              <Button size="sm" variant="outline" disabled={derive.isPending} onClick={() => setConfirmingDerive(false)}>
                Cancelar
              </Button>
            </div>
          ) : (
            <Button
              size="sm"
              className="mt-2 h-auto max-w-full whitespace-normal py-2 text-left"
              data-testid={`derive-start-${reviewRowId}`}
              onClick={() => {
                setDeriveRefusal(null);
                setConfirmingDerive(true);
              }}
            >
              Crear versión corregida a partir de mis decisiones
            </Button>
          )}
        </div>
      ) : null}
    </section>
  );
}
