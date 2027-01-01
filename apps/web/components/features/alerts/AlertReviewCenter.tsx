/**
 * Test Suite ID: S3-04
 * Roadmap Reference: S3-04 Alert Review Center + approve/reject modal
 */
"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  alertRuleLabel,
  alertSeverityPresentation,
  alertStatusLabel,
  isInternalIdentifier,
  type AlertSeverityStatus,
} from "@/lib/alerts/alert-presentation";
import { severityToToken } from "@/lib/ui/severity-tokens";
import { TechnicalDetail } from "@/components/ui/technical-detail";
import { friendlyError } from "@/lib/ui/user-messages";
import { FindingQuote } from "@/components/features/pilot/FindingSourceLine";
import { EPC_CONTROLS, controlLabel } from "@/lib/pilot-review/epc-controls";
import {
  FINDING_TYPE_LABEL,
  type FindingType,
  type PilotQuote,
} from "@/lib/pilot-review/findings";

type AlertSeverity = "critical" | "high" | "medium" | "low";
type AlertStatus = "pending" | "approved" | "rejected";

/** S4: ONE original Budget row / Schedule activity a finding rests on (parser-observed, revision-bound). */
export interface AlertStructuredSource {
  family: "budget" | "schedule";
  documentId: string;
  revisionId: string;
  sourceLocator: string;
  blobSha256?: string;
}

export interface ReviewAlert {
  id: string;
  title: string;
  severity: AlertSeverity;
  status: AlertStatus;
  clauseId?: string;
  addressableClauseId?: string;
  sourceDocumentId?: string;
  evidenceClaim?: string;
  evidenceQuote?: string;
  /** Backend evidence status for risk alerts; absent for alerts without recorded provenance. */
  evidenceStatus?: "VERIFIED" | "NOT_VERIFIED";
  structuredSources?: AlertStructuredSource[];
  /** Raw backend status, shown only through its readable label (unknown -> "Estado desconocido"). */
  backendStatus?: string;
  ruleCode?: string;
  /** Human clause reference (e.g. "12.3"); internal identifiers are never displayed. */
  clauseLabel?: string;
  /** Severity source shared with the Review of the same finding (finding-derived alerts). */
  severityStatus?: AlertSeverityStatus;
  severityProposed?: AlertSeverity;
  /** Present only for finding-derived alerts: where the finding is reviewed. */
  findingReview?: {
    documentId?: string;
    quote?: string;
    pageNumber?: number;
  };
  /**
   * Provisional alert proposed by the AI from a global-review finding (pending, unvalidated severity).
   * It is confirmed ("Confirmar") or dismissed ("No procede", with a reason) by a person.
   */
  aiProposed?: boolean;
  controlId?: string | null;
  findingType?: FindingType | null;
  /** "Qué pedir": the negotiation ask of the finding. */
  negotiationAsk?: string;
  quotes?: PilotQuote[];
  /** Document the quotes belong to (needed to open the PDF on the right page). */
  quoteDocumentId?: string;
  /** Revision of that document the finding was raised on (B1); evidence links only resolve within it. */
  documentRevisionId?: string;
  assignee?: string;
  rejectionReason?: string;
  resolutionNotes?: string;
  rootCause?: string;
}

type ModalState =
  | { kind: "none" }
  | { kind: "approve"; alertId: string }
  | { kind: "reject"; alertId: string }
  | { kind: "resolve"; alertId: string }
  | { kind: "edit"; alertId: string }
  | { kind: "delete"; alertId: string }
  | { kind: "create" };

interface AlertReviewCenterProps {
  projectId: string;
  alerts: ReviewAlert[];
  onApprove?: (alertId: string) => Promise<void>;
  onReject?: (alertId: string, reason: string) => Promise<void>;
  onResolve?: (
    alertId: string,
    resolution: string,
    rootCause?: string,
  ) => Promise<void>;
}

const SEVERITY_RANK: Record<AlertSeverity, number> = {
  critical: 4,
  high: 3,
  medium: 2,
  low: 1,
};

type StatusFilter = "all" | AlertStatus;

export const ALERTS_EMPTY_MESSAGE =
  "No hay resultados disponibles todavía.";

const TYPE_OPTIONS: { value: FindingType; label: string }[] = [
  { value: "RIESGO", label: FINDING_TYPE_LABEL.RIESGO },
  { value: "INCOHERENCIA", label: FINDING_TYPE_LABEL.INCOHERENCIA },
  { value: "AUSENCIA", label: FINDING_TYPE_LABEL.AUSENCIA },
];

function findAlert(items: ReviewAlert[], alertId: string): ReviewAlert | undefined {
  return items.find((item) => item.id === alertId);
}

function severityOf(alert: ReviewAlert) {
  return alertSeverityPresentation({
    severity: alert.severity,
    severityStatus: alert.severityStatus,
    severityProposed: alert.severityProposed,
  });
}

/** Unassessed severities sort after every assessed or proposed one. */
function severityRank(alert: ReviewAlert): number {
  const level = severityOf(alert).level;
  return level ? SEVERITY_RANK[level] : 0;
}

function statusText(alert: ReviewAlert): string {
  return alertStatusLabel(alert.backendStatus ?? alert.status);
}

function statusBadgeVariant(alert: ReviewAlert): "secondary" | "success" | "outline" {
  const label = statusText(alert);
  if (label === "Aprobada" || label === "Resuelta") return "success";
  if (label === "Pendiente") return "secondary";
  return "outline";
}

/** A clause reference people can read, or null. UUIDs and sentinels are never shown. */
function clauseText(alert: ReviewAlert): string | null {
  if (alert.clauseLabel && !isInternalIdentifier(alert.clauseLabel)) return alert.clauseLabel;
  if (alert.clauseId && !isInternalIdentifier(alert.clauseId)) return alert.clauseId;
  return null;
}

const SEVERITY_OPTIONS: { value: AlertSeverity; label: string }[] = [
  { value: "critical", label: "Crítica" },
  { value: "high", label: "Alta" },
  { value: "medium", label: "Media" },
  { value: "low", label: "Baja" },
];

const fieldClass =
  "w-full rounded-md border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const dialogClass =
  "fixed left-1/2 top-1/2 z-50 grid w-[calc(100%-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 gap-3 rounded-lg border bg-background p-6 shadow-lg";

export function AlertReviewCenter({
  projectId,
  alerts,
  onApprove,
  onReject,
  onResolve,
}: AlertReviewCenterProps) {
  const [items, setItems] = useState<ReviewAlert[]>(alerts);
  const [modal, setModal] = useState<ModalState>({ kind: "none" });
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [severityFilter, setSeverityFilter] = useState<AlertSeverity | "all">("all");
  const [controlFilter, setControlFilter] = useState<string>("all");
  const [typeFilter, setTypeFilter] = useState<FindingType | "all">("all");
  const [copiedAlertId, setCopiedAlertId] = useState<string | null>(null);
  const [approveConfirmed, setApproveConfirmed] = useState(false);
  const [rejectReason, setRejectReason] = useState("");
  const [resolutionNotes, setResolutionNotes] = useState("");
  const [rootCause, setRootCause] = useState("");
  const [editTitle, setEditTitle] = useState("");
  const [editSeverity, setEditSeverity] = useState<AlertSeverity>("medium");
  const [createTitle, setCreateTitle] = useState("");
  const [createSeverity, setCreateSeverity] = useState<AlertSeverity>("medium");
  const [createClauseId, setCreateClauseId] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [mutationTechnical, setMutationTechnical] = useState<unknown>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const persistedMode = Boolean(onApprove && onReject && onResolve);

  useEffect(() => {
    setItems(alerts);
  }, [alerts]);

  const activeAlert = useMemo(() => {
    if (modal.kind === "none" || modal.kind === "create") return undefined;
    return findAlert(items, modal.alertId);
  }, [items, modal]);

  const visibleItems = useMemo(
    () =>
      [...items]
        .filter((item) => statusFilter === "all" || item.status === statusFilter)
        .filter((item) => severityFilter === "all" || severityOf(item).level === severityFilter)
        .filter((item) => controlFilter === "all" || item.controlId === controlFilter)
        .filter((item) => typeFilter === "all" || item.findingType === typeFilter)
        .sort((left, right) => severityRank(right) - severityRank(left)),
    [items, statusFilter, severityFilter, controlFilter, typeFilter],
  );

  const closeModal = () => {
    setModal({ kind: "none" });
    setMutationError(null);
    setApproveConfirmed(false);
    setRejectReason("");
    setResolutionNotes("");
    setRootCause("");
    triggerRef.current?.focus();
  };

  const openApprove = (alertId: string, trigger: HTMLButtonElement) => {
    triggerRef.current = trigger;
    setApproveConfirmed(false);
    setModal({ kind: "approve", alertId });
  };

  const openReject = (alertId: string, trigger: HTMLButtonElement) => {
    triggerRef.current = trigger;
    setRejectReason("");
    setModal({ kind: "reject", alertId });
  };

  const openResolve = (alertId: string, trigger: HTMLButtonElement) => {
    triggerRef.current = trigger;
    setResolutionNotes("");
    setRootCause("");
    setModal({ kind: "resolve", alertId });
  };

  const openEdit = (alertId: string, trigger: HTMLButtonElement) => {
    triggerRef.current = trigger;
    const current = findAlert(items, alertId);
    setEditTitle(current?.title ?? "");
    setEditSeverity(current?.severity ?? "medium");
    setModal({ kind: "edit", alertId });
  };

  const openDelete = (alertId: string, trigger: HTMLButtonElement) => {
    triggerRef.current = trigger;
    setModal({ kind: "delete", alertId });
  };

  const openCreate = (trigger: HTMLButtonElement) => {
    triggerRef.current = trigger;
    setCreateTitle("");
    setCreateSeverity("medium");
    setCreateClauseId("");
    setModal({ kind: "create" });
  };

  const saveApprove = async () => {
    if (modal.kind !== "approve" || !approveConfirmed) return;
    if (persistedMode && onApprove) {
      setIsSaving(true);
      setMutationError(null);
      try {
        await onApprove(modal.alertId);
        closeModal();
      } catch (error) {
        setMutationError(friendlyError(error, "No se pudo aprobar la alerta"));
        setMutationTechnical(error);
      } finally {
        setIsSaving(false);
      }
      return;
    }
    setItems((prev) =>
      prev.map((item) =>
        item.id === modal.alertId ? { ...item, status: "approved", rejectionReason: undefined } : item,
      ),
    );
    closeModal();
  };

  const saveReject = async () => {
    if (modal.kind !== "reject" || rejectReason.trim().length === 0) return;
    if (persistedMode && onReject) {
      setIsSaving(true);
      setMutationError(null);
      try {
        await onReject(modal.alertId, rejectReason.trim());
        closeModal();
      } catch (error) {
        setMutationError(friendlyError(error, "No se pudo rechazar la alerta"));
        setMutationTechnical(error);
      } finally {
        setIsSaving(false);
      }
      return;
    }
    setItems((prev) =>
      prev.map((item) =>
        item.id === modal.alertId
          ? { ...item, status: "rejected", rejectionReason: rejectReason.trim() }
          : item,
      ),
    );
    closeModal();
  };

  const requiresRootCause = (severity: AlertSeverity): boolean =>
    severity === "critical" || severity === "high";

  const saveResolve = async () => {
    if (modal.kind !== "resolve" || !activeAlert) return;
    if (resolutionNotes.trim().length === 0) return;
    if (requiresRootCause(activeAlert.severity) && rootCause.trim().length === 0) {
      return;
    }

    if (persistedMode && onResolve) {
      setIsSaving(true);
      setMutationError(null);
      try {
        await onResolve(
          modal.alertId,
          resolutionNotes.trim(),
          rootCause.trim() || undefined,
        );
        closeModal();
      } catch (error) {
        setMutationError(friendlyError(error, "No se pudo resolver la alerta"));
        setMutationTechnical(error);
      } finally {
        setIsSaving(false);
      }
      return;
    }

    setItems((prev) =>
      prev.map((item) =>
        item.id === modal.alertId
          ? {
              ...item,
              status: "approved",
              resolutionNotes: resolutionNotes.trim(),
              rootCause: requiresRootCause(item.severity) ? rootCause : undefined,
              rejectionReason: undefined,
            }
          : item,
      ),
    );
    closeModal();
  };

  const saveEdit = () => {
    if (modal.kind !== "edit") return;
    setItems((prev) =>
      prev.map((item) =>
        item.id === modal.alertId
          ? { ...item, title: editTitle.trim() || item.title, severity: editSeverity }
          : item,
      ),
    );
    closeModal();
  };

  const saveDelete = () => {
    if (modal.kind !== "delete") return;
    setItems((prev) => prev.filter((item) => item.id !== modal.alertId));
    closeModal();
  };

  const saveCreate = () => {
    if (modal.kind !== "create" || createTitle.trim().length === 0) return;
    const nextId = `a-${items.length + 1}`;
    setItems((prev) => [
      ...prev,
      {
        id: nextId,
        title: createTitle.trim(),
        severity: createSeverity,
        status: "pending",
        clauseId: createClauseId.trim() || undefined,
        assignee: undefined,
      },
    ]);
    closeModal();
  };

  const buildProcurementMessage = (alert: ReviewAlert): string =>
    [
      `Alerta de C2Pro: ${alert.title}`,
      `Gravedad: ${severityOf(alert).label}`,
      `Estado: ${statusText(alert)}`,
      `Cláusula: ${clauseText(alert) ?? "—"}`,
      `Qué pedir: ${alert.negotiationAsk ?? "—"}`,
      `Afirmación: ${alert.evidenceClaim ?? "—"}`,
      `Cita: ${alert.evidenceQuote ?? alert.quotes?.[0]?.text ?? "—"}`,
      `Responsable: ${alert.assignee ?? "—"}`,
      "Revisa la evidencia en el documento y confirma la respuesta del proveedor o la acción correctora.",
    ].join("\n");

  const copyMessage = async (alert: ReviewAlert) => {
    setCopiedAlertId(alert.id);
    try {
      await navigator.clipboard?.writeText(buildProcurementMessage(alert));
    } catch {
      // Browser permission can be denied in QA/demo contexts; keep the UI action visible.
    }
  };

  const reviewHref = (alert: ReviewAlert): string =>
    "/projects/" +
    encodeURIComponent(projectId) +
    "/review" +
    (alert.findingReview?.documentId
      ? "?itemId=" + encodeURIComponent(alert.findingReview.documentId)
      : "");

  const hasAiProposed = alerts.some((alert) => alert.aiProposed);

  return (
    <section aria-label="Centro de revisión de alertas" data-project-id={projectId} className="space-y-4">
      <div className="flex flex-col gap-3 md:flex-row md:items-end md:justify-between">
        <div className="space-y-2">
          <h1 className="text-2xl font-bold tracking-tight">Riesgos y alertas del contrato</h1>
          <div className="flex items-center gap-2">
            <label className="text-sm text-muted-foreground" htmlFor="alert-status-filter">
              Filtrar por estado
            </label>
            <select
              id="alert-status-filter"
              className="h-9 rounded-md border border-input bg-background px-3 text-sm"
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as StatusFilter)}
            >
              <option value="all">Todos los estados</option>
              <option value="pending">Pendientes</option>
              <option value="approved">{hasAiProposed ? "Confirmadas" : "Aprobadas"}</option>
              <option value="rejected">{hasAiProposed ? "No proceden" : "Rechazadas"}</option>
            </select>
          </div>
          <div className="flex flex-wrap items-center gap-2" data-testid="alert-filters">
            <label className="sr-only" htmlFor="alert-severity-filter">Filtrar por gravedad</label>
            <select
              id="alert-severity-filter"
              className="h-9 rounded-md border border-input bg-background px-3 text-sm"
              value={severityFilter}
              onChange={(event) => setSeverityFilter(event.target.value as AlertSeverity | "all")}
            >
              <option value="all">Todas las gravedades</option>
              {SEVERITY_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>{option.label}</option>
              ))}
            </select>
            <label className="sr-only" htmlFor="alert-control-filter">Filtrar por control</label>
            <select
              id="alert-control-filter"
              className="h-9 max-w-xs rounded-md border border-input bg-background px-3 text-sm"
              value={controlFilter}
              onChange={(event) => setControlFilter(event.target.value)}
            >
              <option value="all">Todos los controles</option>
              {EPC_CONTROLS.map((control) => (
                <option key={control.id} value={control.id}>{control.id} · {control.name}</option>
              ))}
            </select>
            <label className="sr-only" htmlFor="alert-type-filter">Filtrar por tipo</label>
            <select
              id="alert-type-filter"
              className="h-9 rounded-md border border-input bg-background px-3 text-sm"
              value={typeFilter}
              onChange={(event) => setTypeFilter(event.target.value as FindingType | "all")}
            >
              <option value="all">Todos los tipos</option>
              {TYPE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>{option.label}</option>
              ))}
            </select>
          </div>
        </div>
        {!persistedMode ? (
          <Button type="button" size="sm" onClick={(event) => openCreate(event.currentTarget)}>
            Nueva alerta
          </Button>
        ) : null}
      </div>

      <div className="rounded-md border bg-card">
        <Table aria-label="Alertas del proyecto">
          <TableHeader>
            <TableRow>
              <TableHead>Alerta</TableHead>
              <TableHead>Severidad</TableHead>
              <TableHead>Estado</TableHead>
              <TableHead>Cláusula</TableHead>
              <TableHead>Evidencia</TableHead>
              <TableHead>Responsable</TableHead>
              <TableHead className="text-right">Acciones</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {visibleItems.length === 0 ? (
              <TableRow>
                <TableCell colSpan={7} className="py-8 text-center text-muted-foreground">
                  {items.length === 0 ? (
                    <span data-testid="alerts-empty">{ALERTS_EMPTY_MESSAGE}</span>
                  ) : "No hay alertas para este filtro."}
                </TableCell>
              </TableRow>
            ) : null}
            {visibleItems.map((alert) => {
              const severity = severityOf(alert);
              const ruleLabel = alertRuleLabel(alert.ruleCode);
              const clause = clauseText(alert);
              const finding = alert.findingReview;
              return (
                <TableRow key={alert.id} data-testid={"alert-row-" + alert.id}>
                  <TableCell className="max-w-xs font-medium">
                    <div>{alert.title}</div>
                    {alert.aiProposed ? (
                      <div className="mt-1 flex flex-wrap items-center gap-1 text-xs font-normal text-muted-foreground">
                        <Badge variant="outline" data-testid={"alert-ai-badge-" + alert.id}
                          title="Propuesta generada por IA, pendiente de que una persona la confirme.">
                          Propuesta por IA
                        </Badge>
                        {alert.findingType ? <Badge variant="secondary">{FINDING_TYPE_LABEL[alert.findingType]}</Badge> : null}
                        {alert.controlId ? <span data-testid={"alert-control-" + alert.id}>{controlLabel(alert.controlId)}</span> : null}
                      </div>
                    ) : null}
                    {alert.negotiationAsk ? (
                      <p className="mt-1 text-xs font-normal" data-testid={"alert-ask-" + alert.id}>
                        <span className="font-semibold">Qué pedir: </span>{alert.negotiationAsk}
                      </p>
                    ) : null}
                  </TableCell>
                  <TableCell>
                    <Badge
                      variant="outline"
                      className={severity.level ? severityToToken(severity.level) : "text-muted-foreground"}
                      data-testid={"alert-severity-" + alert.id}
                      data-severity-status={severity.status}
                      title={
                        severity.status === "UNASSESSED"
                          ? "La severidad de este hallazgo aún no se ha evaluado."
                          : severity.status === "PROPOSED_UNVALIDATED"
                            ? "Severidad propuesta por IA, pendiente de confirmación humana."
                            : undefined
                      }
                    >
                      {severity.label}
                    </Badge>
                  </TableCell>
                  <TableCell>
                    <div className="flex flex-wrap gap-1">
                      <Badge variant={statusBadgeVariant(alert)} data-testid={"alert-status-" + alert.id}>
                        {statusText(alert)}
                      </Badge>
                      {ruleLabel ? <Badge variant="warning">{ruleLabel}</Badge> : null}
                    </div>
                  </TableCell>
                  <TableCell>
                    {alert.addressableClauseId && alert.sourceDocumentId ? (
                      <Link
                        className="text-primary underline-offset-4 hover:underline"
                        href={
                          "/projects/" +
                          encodeURIComponent(projectId) +
                          "/evidence?documentId=" +
                          encodeURIComponent(alert.sourceDocumentId) +
                          "&highlightId=" +
                          encodeURIComponent(alert.addressableClauseId)
                        }
                        aria-label={"Ver evidencia en el documento: " + (clause ?? alert.title)}
                      >
                        {clause ?? "Ver cláusula"}
                      </Link>
                    ) : (
                      clause ?? "—"
                    )}
                  </TableCell>
                  <TableCell className="max-w-sm">
                    {alert.evidenceClaim ||
                    alert.evidenceQuote ||
                    alert.structuredSources?.length ||
                    alert.evidenceStatus ||
                    alert.quotes?.length ||
                    finding ? (
                      <div className="space-y-1 text-sm">
                        {alert.evidenceStatus ? (
                          <div
                            data-testid={"alert-evidence-status-" + alert.id}
                            data-evidence-status={alert.evidenceStatus}
                            className="text-xs text-muted-foreground"
                          >
                            {alert.evidenceStatus === "VERIFIED"
                              ? "Cita localizada en el documento"
                              : "Cita sin verificar. Comprueba la fuente antes de decidir."}
                          </div>
                        ) : null}
                        {alert.quotes?.map((quote, index) => (
                          <FindingQuote key={alert.id + "-quote-" + index} projectId={projectId}
                            documentId={alert.quoteDocumentId ?? null} findingId={alert.id} quoteIndex={index} quote={quote}
                            revisionId={alert.documentRevisionId ?? null}
                            testId={"alert-quote-" + alert.id + "-" + index} />
                        ))}
                        {alert.evidenceClaim ? <div>{alert.evidenceClaim}</div> : null}
                        {alert.evidenceQuote ? (
                          <q className="text-sm text-muted-foreground">{alert.evidenceQuote}</q>
                        ) : null}
                        {finding?.quote ? (
                          <q
                            className="block text-sm text-muted-foreground"
                            data-testid={"alert-finding-quote-" + alert.id}
                          >
                            {finding.quote}
                          </q>
                        ) : null}
                        {finding?.pageNumber ? (
                          <div
                            className="text-xs text-muted-foreground"
                            data-testid={"alert-finding-page-" + alert.id}
                          >
                            Página {finding.pageNumber}
                          </div>
                        ) : null}
                        {finding ? (
                          <Link
                            className="text-primary underline-offset-4 hover:underline"
                            href={reviewHref(alert)}
                            aria-label={"Ver en Revisión: " + alert.title}
                          >
                            Ver en Revisión
                          </Link>
                        ) : null}
                        {alert.structuredSources?.length ? (
                          <ul data-testid={"alert-structured-sources-" + alert.id} className="text-sm">
                            {alert.structuredSources.map((source) => (
                              <li key={source.family + source.revisionId + source.sourceLocator}>
                                <Link
                                  className="text-primary underline-offset-4 hover:underline"
                                  href={
                                    "/projects/" +
                                    encodeURIComponent(projectId) +
                                    "/evidence?documentId=" +
                                    encodeURIComponent(source.documentId) +
                                    "&revisionId=" +
                                    encodeURIComponent(source.revisionId) +
                                    "&locator=" +
                                    encodeURIComponent(source.sourceLocator) +
                                    (source.blobSha256
                                      ? "&expectedHash=" + encodeURIComponent(source.blobSha256)
                                      : "")
                                  }
                                  aria-label={
                                    "Ver el original: " +
                                    (source.family === "budget" ? "fila de presupuesto " : "actividad del cronograma ") +
                                    source.sourceLocator
                                  }
                                >
                                  {source.family === "budget" ? "Fila de presupuesto " : "Actividad del cronograma "}
                                  {source.sourceLocator}
                                </Link>
                              </li>
                            ))}
                          </ul>
                        ) : null}
                      </div>
                    ) : (
                      "—"
                    )}
                  </TableCell>
                  <TableCell>{alert.assignee ?? "—"}</TableCell>
                  <TableCell>
                    <div className="flex flex-wrap justify-end gap-1">
                      <Button
                        type="button"
                        size="sm"
                        aria-label={(alert.aiProposed ? "Confirmar: " : "Aprobar: ") + alert.title}
                        onClick={(event) => openApprove(alert.id, event.currentTarget)}
                      >
                        {alert.aiProposed ? "Confirmar" : "Aprobar"}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        aria-label={(alert.aiProposed ? "No procede: " : "Rechazar: ") + alert.title}
                        onClick={(event) => openReject(alert.id, event.currentTarget)}
                      >
                        {alert.aiProposed ? "No procede" : "Rechazar"}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        aria-label={"Resolver: " + alert.title}
                        onClick={(event) => openResolve(alert.id, event.currentTarget)}
                      >
                        Resolver
                      </Button>
                      {!persistedMode ? (
                        <>
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            aria-label={"Editar: " + alert.title}
                            onClick={(event) => openEdit(alert.id, event.currentTarget)}
                          >
                            Editar
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            aria-label={"Eliminar: " + alert.title}
                            onClick={(event) => openDelete(alert.id, event.currentTarget)}
                          >
                            Eliminar
                          </Button>
                        </>
                      ) : null}
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        aria-label={"Copiar mensaje: " + alert.title}
                        onClick={() => {
                          copyMessage(alert).catch(() => {
                            // Clipboard failures are already handled by copyMessage.
                          });
                        }}
                      >
                        Copiar mensaje
                      </Button>
                      {copiedAlertId === alert.id ? (
                        <span className="self-center text-xs text-muted-foreground">Copiado</span>
                      ) : null}
                    </div>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>

      {mutationError ? (
        <div role="alert" className="text-sm text-destructive">
          <p>{mutationError}</p>
          <TechnicalDetail error={mutationTechnical} />
        </div>
      ) : null}

      {modal.kind === "approve" ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={activeAlert?.aiProposed ? "Confirmar hallazgo" : "Aprobar alerta"}
          className={dialogClass}
          onKeyDown={(event) => {
            if (event.key === "Escape") closeModal();
          }}
        >
          <h2 className="text-lg font-semibold">{activeAlert?.aiProposed ? "Confirmar hallazgo" : "Aprobar alerta"}</h2>
          <p data-testid="alert-modal-context" className="text-sm text-muted-foreground">
            {activeAlert?.title ?? "Alerta desconocida"}
          </p>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={approveConfirmed}
              onChange={(event) => setApproveConfirmed(event.target.checked)}
            />
            {activeAlert?.aiProposed ? "He revisado la evidencia disponible y confirmo este hallazgo." : "Confirmo la aprobación"}
          </label>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={closeModal}>
              Cancelar
            </Button>
            <Button
              type="button"
              onClick={() => void saveApprove()}
              disabled={!approveConfirmed || isSaving}
            >
              {activeAlert?.aiProposed ? "Confirmar hallazgo" : "Confirmar aprobación"}
            </Button>
          </div>
        </div>
      ) : null}

      {modal.kind === "reject" ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={activeAlert?.aiProposed ? "No procede" : "Rechazar alerta"}
          className={dialogClass}
          onKeyDown={(event) => {
            if (event.key === "Escape") closeModal();
          }}
        >
          <h2 className="text-lg font-semibold">{activeAlert?.aiProposed ? "No procede" : "Rechazar alerta"}</h2>
          <p data-testid="alert-modal-context" className="text-sm text-muted-foreground">
            {activeAlert?.title ?? "Alerta desconocida"}
          </p>
          <label htmlFor="reject-reason" className="text-sm font-medium">
            {activeAlert?.aiProposed ? "Por qué no procede (obligatorio)" : "Motivo del rechazo"}
          </label>
          <textarea
            id="reject-reason"
            className={fieldClass}
            value={rejectReason}
            onChange={(event) => setRejectReason(event.target.value)}
          />
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={closeModal}>
              Cancelar
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={() => void saveReject()}
              disabled={rejectReason.trim().length === 0 || isSaving}
            >
              {activeAlert?.aiProposed ? "Registrar «No procede»" : "Confirmar rechazo"}
            </Button>
          </div>
        </div>
      ) : null}

      {modal.kind === "resolve" ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Resolver alerta"
          className={dialogClass}
          onKeyDown={(event) => {
            if (event.key === "Escape") closeModal();
          }}
        >
          <h2 className="text-lg font-semibold">Resolver alerta</h2>
          <p data-testid="alert-modal-context" className="text-sm text-muted-foreground">
            {activeAlert?.title ?? "Alerta desconocida"}
          </p>
          <label htmlFor="resolution-notes" className="text-sm font-medium">
            Notas de resolución
          </label>
          <textarea
            id="resolution-notes"
            className={fieldClass}
            value={resolutionNotes}
            onChange={(event) => setResolutionNotes(event.target.value)}
          />
          {activeAlert && requiresRootCause(activeAlert.severity) ? (
            <>
              <label htmlFor="root-cause" className="text-sm font-medium">
                Causa raíz
              </label>
              <select
                id="root-cause"
                className={fieldClass}
                value={rootCause}
                onChange={(event) => setRootCause(event.target.value)}
              >
                <option value="">Selecciona la causa raíz</option>
                <option value="schedule_delay">Retraso de planificación</option>
                <option value="resource_constraint">Limitación de recursos</option>
                <option value="scope_change">Cambio de alcance</option>
                <option value="external_dependency">Dependencia externa</option>
                <option value="technical_issue">Problema técnico</option>
                <option value="budget_overrun">Sobrecoste</option>
                <option value="quality_issue">Problema de calidad</option>
                <option value="other">Otra</option>
              </select>
            </>
          ) : null}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={closeModal}>
              Cancelar
            </Button>
            <Button
              type="button"
              onClick={() => void saveResolve()}
              disabled={
                isSaving ||
                resolutionNotes.trim().length === 0 ||
                (activeAlert
                  ? requiresRootCause(activeAlert.severity) && rootCause.trim().length === 0
                  : false)
              }
            >
              Confirmar resolución
            </Button>
          </div>
        </div>
      ) : null}

      {modal.kind === "edit" ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Editar alerta"
          className={dialogClass}
          onKeyDown={(event) => {
            if (event.key === "Escape") closeModal();
          }}
        >
          <h2 className="text-lg font-semibold">Editar alerta</h2>
          <label htmlFor="edit-title" className="text-sm font-medium">
            Título
          </label>
          <input
            id="edit-title"
            className={fieldClass}
            value={editTitle}
            onChange={(event) => setEditTitle(event.target.value)}
          />
          <label htmlFor="edit-severity" className="text-sm font-medium">
            Severidad
          </label>
          <select
            id="edit-severity"
            className={fieldClass}
            value={editSeverity}
            onChange={(event) => setEditSeverity(event.target.value as AlertSeverity)}
          >
            {SEVERITY_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={closeModal}>
              Cancelar
            </Button>
            <Button type="button" onClick={saveEdit}>
              Guardar cambios
            </Button>
          </div>
        </div>
      ) : null}

      {modal.kind === "delete" ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Eliminar alerta"
          className={dialogClass}
          onKeyDown={(event) => {
            if (event.key === "Escape") closeModal();
          }}
        >
          <p>¿Eliminar la alerta definitivamente?</p>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={closeModal}>
              Cancelar
            </Button>
            <Button type="button" variant="destructive" onClick={saveDelete}>
              Confirmar eliminación
            </Button>
          </div>
        </div>
      ) : null}

      {modal.kind === "create" ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Crear alerta"
          className={dialogClass}
          onKeyDown={(event) => {
            if (event.key === "Escape") closeModal();
          }}
        >
          <h2 className="text-lg font-semibold">Nueva alerta</h2>
          <label htmlFor="create-title" className="text-sm font-medium">
            Título
          </label>
          <input
            id="create-title"
            className={fieldClass}
            value={createTitle}
            onChange={(event) => setCreateTitle(event.target.value)}
          />
          <label htmlFor="create-severity" className="text-sm font-medium">
            Severidad
          </label>
          <select
            id="create-severity"
            className={fieldClass}
            value={createSeverity}
            onChange={(event) => setCreateSeverity(event.target.value as AlertSeverity)}
          >
            {SEVERITY_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <label htmlFor="create-clause-id" className="text-sm font-medium">
            Referencia de cláusula
          </label>
          <input
            id="create-clause-id"
            className={fieldClass}
            value={createClauseId}
            onChange={(event) => setCreateClauseId(event.target.value)}
          />
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={closeModal}>
              Cancelar
            </Button>
            <Button type="button" onClick={saveCreate} disabled={createTitle.trim().length === 0}>
              Crear alerta
            </Button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
