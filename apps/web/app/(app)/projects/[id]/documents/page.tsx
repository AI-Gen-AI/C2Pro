'use client';

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { AlertTriangle, ArrowLeft, CheckCircle2, Clock, Eye, FileText, ListRestart, Loader2, RefreshCw, Search, ShieldCheck, Trash2, Upload } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { statusToToken } from '@/lib/ui/severity-tokens';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { AnalysisProgressTracker } from '@/components/features/analysis/AnalysisProgressTracker';
import { TripletChecklist } from '@/components/features/documents/TripletChecklist';
import { isDocumentProcessingInFlight } from '@/lib/documents/processing-state';
import { localizeStatusDetail } from '@/lib/documents/status-detail';
import { selectiveStatusLabel } from '@/lib/pilot-review/selective-status';
import { useSelectiveRun } from '@/lib/pilot-review/use-selective-run';
import type { DocumentType as ApiDocumentType } from '@/lib/api/generated/models';
import { useProjectDocuments } from '@/hooks/useProjectDocuments';
import { useProjectCoherenceActions } from '@/hooks/useProjectCoherenceActions';
import { apiClient } from '@/lib/api/client';
import { useDeleteDocumentEndpointApiV1DocumentsDocumentIdDelete } from '@/lib/api/generated/documents/documents';
import { showToast } from '@/lib/ui/toast';
import { formatFileSize, type DocumentLifecycleStatus } from '@/types/document';
import { DocumentUploadDropzone } from '@/components/features/documents/DocumentUploadDropzone';
import { DocumentReadFeedback } from '@/components/features/documents/DocumentReadFeedback';
import { useProject } from '@/hooks/useProject';
import { useUserRole } from '@/lib/clerk-tenant';
import {
  reextractBudgetSourceRows,
  type BudgetReextractionResult,
} from '@/lib/documents/reextractBudgetSource';

const LIFECYCLE_LABELS: Record<DocumentLifecycleStatus, string> = {
  uploaded: 'Subido',
  processing: 'En proceso',
  parsed: 'Leído',
  analysis_pending: 'Análisis pendiente',
  review_required: 'Requiere revisión',
  analyzed: 'Analizado',
  needs_changes: 'Requiere cambios',
  failed_retryable: 'Análisis no completado',
  error: 'Error',
};

/** La guía de primera sesión enlaza con el tipo ya elegido: ?subir=contrato, cronograma o presupuesto. */
const UPLOAD_PARAM_TYPES: Record<string, ApiDocumentType> = {
  contrato: 'contract',
  cronograma: 'schedule',
  presupuesto: 'budget',
};

function processingFailureTitle(code?: string, detail?: string): string | undefined {
  // Punto 3: sin autorización de IA el proyecto no analiza nada. El título lo dice y el detalle
  // trae la acción del administrador; no se ofrece reintento porque no cambia el consentimiento.
  if (code === 'AI_AUTHORIZATION_REQUIRED') {
    return 'Bloqueado: falta autorización de IA';
  }
  // Punto 4: un presupuesto en PDF o Word no puede dar partidas; el formato admitido es Excel.
  if (code === 'STRUCTURED_SOURCE_FORMAT') {
    return 'El presupuesto debe estar en Excel (.xlsx)';
  }
  if (code === 'N4_BUDGET_EXCEEDED' || detail?.startsWith('AI budget limit reached.')) {
    return 'Límite de gasto de IA alcanzado';
  }
  if (code === 'N4_BUDGET_NOT_CONFIGURED' || detail?.startsWith('AI budget authorization required:')) {
    return 'Bloqueado: falta configurar el tope de gasto de IA';
  }
  if (code === 'N4_PARTIAL_RESULTS' || detail?.startsWith('Partial N4 findings')) {
    return 'Resultados parciales';
  }
  if (code === 'N4_PRIOR_RUN_RECONCILIATION_REQUIRED' || detail?.startsWith('An earlier N4 execution')) {
    return 'Pendiente de comprobación de una ejecución anterior';
  }
  return undefined;
}

const LIFECYCLE_ORDER = Object.keys(LIFECYCLE_LABELS) as DocumentLifecycleStatus[];

function isLifecycleStatus(value: string | undefined): value is DocumentLifecycleStatus {
  return value !== undefined && Object.prototype.hasOwnProperty.call(LIFECYCLE_LABELS, value);
}

/**
 * The backend lifecycle state when present. Older payloads only carry the polling status,
 * whose "parsed" bucket includes documents never analyzed, so they never resolve to "analyzed".
 */
function resolveLifecycle(
  lifecycleStatus: DocumentLifecycleStatus | undefined,
  status: string,
): DocumentLifecycleStatus {
  if (isLifecycleStatus(lifecycleStatus)) {
    return lifecycleStatus;
  }
  switch (status) {
    case 'processing':
      return 'processing';
    case 'parsed':
      return 'parsed';
    case 'error':
      return 'error';
    default:
      return 'uploaded';  // queued or unknown → treat as queued, not errored
  }
}

function getStatusIcon(status: DocumentLifecycleStatus) {
  switch (status) {
    case 'analyzed':
      return CheckCircle2;
    case 'error':
    case 'needs_changes':
    case 'failed_retryable':
      return AlertTriangle;
    case 'review_required':
      return Eye;
    default:
      return Clock;
  }
}

function getStatusColor(status: DocumentLifecycleStatus): string {
  // Parsed / pending / awaiting-a-human documents are not finished: keep them
  // neutral, not success-green. A durable rejection or an exhausted retry is
  // routed through the same "error" token as a system error -- it is
  // attention the user must act on, not a still-succeeding state.
  if (status === 'parsed' || status === 'analysis_pending' || status === 'review_required') {
    return statusToToken('uploaded');
  }
  if (status === 'needs_changes' || status === 'failed_retryable') {
    return statusToToken('error');
  }
  return statusToToken(status);
}

function labelType(type: string): string {
  if (!type) {
    return 'Documento';
  }
  const SPANISH_TYPES: Record<string, string> = {
    contract: 'Contrato',
    budget: 'Presupuesto',
    schedule: 'Cronograma',
    technical_spec: 'Especificación técnica',
    drawing: 'Plano',
    specification: 'Especificación',
    other: 'Otro',
  };
  const known = SPANISH_TYPES[type.toLowerCase()];
  if (known) {
    return known;
  }
  return type.charAt(0).toUpperCase() + type.slice(1);
}

function sortedUniqueTypes(rows: Array<{ type: string }>) {
  const types = new Set<string>();

  for (const row of rows) {
    types.add(row.type);
  }

  return Array.from(types).sort((a, b) => a.localeCompare(b));
}

function mutationFailureMessage(error: unknown, fallback: string): string {
  const maybeResponse = error as {
    response?: { data?: { detail?: unknown } };
  };
  const detail = maybeResponse.response?.data?.detail;

  if (typeof detail === 'string' && detail.trim()) {
    return detail;
  }

  return error instanceof Error && error.message
    ? error.message
    : fallback;
}

export default function ProjectDocumentsPage() {
  const params = useParams();
  const router = useRouter();
  const projectId = params.id as string;
  const { data: project } = useProject(projectId);
  const { documents, hasData, loading, error, refetch } = useProjectDocuments(projectId);
  const [retryingList, setRetryingList] = useState(false);
  const { selective, byDocument, pendingDecisions } = useSelectiveRun(projectId);
  const hasTechnicalSpecification = documents.some((doc) => doc.type === 'technical_spec');
  const { evaluateCoherence, isEvaluating } = useProjectCoherenceActions(projectId);
  const deleteDocument = useDeleteDocumentEndpointApiV1DocumentsDocumentIdDelete();
  const projectName = project?.name?.trim() || projectId;

  const [searchQuery, setSearchQuery] = useState('');
  const [typeFilter, setTypeFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [uploadDialogOpen, setUploadDialogOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [documentToDelete, setDocumentToDelete] = useState<{ id: string; name: string } | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const [retryingDocumentId, setRetryingDocumentId] = useState<string | null>(null);
  const [defaultUploadType, setDefaultUploadType] = useState<ApiDocumentType | null>(null);
  // La guía de primera sesión llega con el tipo ya elegido (?subir=contrato): abre el diálogo de
  // subida con ese tipo. El parámetro se retira de la URL para que cerrar el diálogo no lo reabra.
  const searchParams = useSearchParams();
  const uploadParam = searchParams.get('subir');
  useEffect(() => {
    if (!uploadParam) return;
    const requestedType = UPLOAD_PARAM_TYPES[uploadParam];
    if (requestedType) {
      setDefaultUploadType(requestedType);
      setUploadDialogOpen(true);
    }
    router.replace(`/projects/${projectId}/documents`, { scroll: false });
  }, [uploadParam, projectId, router]);
  const [versionTarget, setVersionTarget] = useState<{ id: string; name: string } | null>(null);
  const [versionFile, setVersionFile] = useState<File | null>(null);
  const [isUploadingVersion, setIsUploadingVersion] = useState(false);
  // ADR-032: asking for a human trust decision on the CURRENT revision of a Budget/Schedule.
  const [trustTarget, setTrustTarget] = useState<{ id: string; name: string } | null>(null);
  const [isRequestingTrust, setIsRequestingTrust] = useState(false);

  // Re-derive the original XLSX rows of an already analysed budget (same document/revision/hash).
  const { hasPermission } = useUserRole();
  const canManageDocuments = hasPermission('manage:documents');
  const [reextractTarget, setReextractTarget] = useState<{ id: string; name: string } | null>(null);
  const [isReextracting, setIsReextracting] = useState(false);
  const [reextractResult, setReextractResult] = useState<BudgetReextractionResult | null>(null);

  const handleReextractSource = async () => {
    if (!reextractTarget) return;
    setIsReextracting(true);
    setReextractResult(null);
    try {
      setReextractResult(await reextractBudgetSourceRows(projectId, reextractTarget.id));
    } catch (error) {
      showToast(mutationFailureMessage(error, 'No se pudieron actualizar las partidas del Excel.'));
    } finally {
      setIsReextracting(false);
    }
  };

  const handleRequestTrust = async () => {
    if (!trustTarget) return;
    setIsRequestingTrust(true);
    try {
      const revisions = await apiClient.get<Array<{ revision_id: string; is_current?: boolean }>>(
        `/documents/${trustTarget.id}/revisions`,
      );
      const current = revisions.data.find((revision) => revision.is_current);
      if (!current) {
        throw new Error('La versión actual de este documento no está disponible.');
      }
      await apiClient.post(
        `/documents/${trustTarget.id}/revisions/${current.revision_id}/trust-candidate`,
        {
          // Deterministic per revision: retrying the same request is an idempotent replay.
          idempotency_key: `ui-trust-request-${current.revision_id}`,
          reason: 'Un usuario ha pedido una decisión humana de confianza sobre la versión actual de esta fuente.',
        },
      );
      setTrustTarget(null);
      showToast('Validación solicitada. Una persona revisará este documento.');
      router.push(`/projects/${projectId}/review`);
    } catch (error) {
      showToast(mutationFailureMessage(error, 'No se pudo pedir la validación del documento.'));
    } finally {
      setIsRequestingTrust(false);
    }
  };

  // A new version keeps the same logical document: the backend appends an immutable revision
  // and re-processes it. Uploading through "Upload Document" instead would create a second
  // document and break the revision history.
  const handleUploadNewVersion = async () => {
    if (!versionTarget || !versionFile) return;
    setIsUploadingVersion(true);
    try {
      const formData = new FormData();
      formData.append('file', versionFile);
      await apiClient.patch(`/documents/${versionTarget.id}/file`, formData);
    } catch (error) {
      showToast(mutationFailureMessage(error, 'No se pudo subir la nueva versión.'));
      return;
    } finally {
      setIsUploadingVersion(false);
    }
    // La versión ya está subida: si el refresco falla se dice que no se pudo leer la lista, no que
    // no se pudo subir. Un «no se pudo subir» aquí invita a repetir y duplica la revisión.
    setVersionTarget(null);
    setVersionFile(null);
    try {
      await refetch();
    } catch {
      showToast('La nueva versión se subió, pero no se pudo actualizar la lista. Recarga la página.');
    }
  };

  const handleRetryProcessing = async (docId: string) => {
    setRetryingDocumentId(docId);
    try {
      await apiClient.post(`/projects/${projectId}/documents/${docId}/reprocess`);
      try {
        await refetch();
      } catch {
        showToast('El reintento se pidió, pero no se pudo actualizar la lista. Recarga la página.');
      }
    } catch (error) {
      const status = (error as { response?: { status?: number } } | null)?.response?.status;
      if (status === 409) {
        showToast('Este documento ya no admite el reintento. Revisa su estado.');
        // El aviso útil ya está dado: un refresco que falle no añade otro encima.
        try {
          await refetch();
        } catch {
          // sin aviso nuevo
        }
      } else {
        showToast('No se pudo reintentar el procesamiento. Inténtalo más tarde.');
      }
    } finally {
      setRetryingDocumentId(null);
    }
  };

  const handleUploadComplete = () => {
    setUploadDialogOpen(false);
    setDefaultUploadType(null);
    return refetch();
  };

  const handleOpenUploadDialog = (type?: ApiDocumentType) => {
    setDefaultUploadType(type ?? null);
    setUploadDialogOpen(true);
  };

  const handleDeleteClick = (docId: string, docName: string) => {
    setDocumentToDelete({ id: docId, name: docName });
    setDeleteDialogOpen(true);
  };

  const handleDeleteConfirm = async () => {
    if (!documentToDelete) return;
    setIsDeleting(true);
    try {
      await deleteDocument.mutateAsync({ documentId: documentToDelete.id });
      setDeleteDialogOpen(false);
      setDocumentToDelete(null);
      // El borrado ya está hecho: si el refresco falla, se dice que no se pudo leer la lista, no que
      // no se pudo borrar.
      await refetch().catch(() => {
        showToast('El documento se borró, pero no se pudo actualizar la lista. Recarga la página.');
      });
    } catch (error) {
      showToast(mutationFailureMessage(error, 'No se pudo eliminar el documento.'));
    } finally {
      setIsDeleting(false);
    }
  };

  const rows = useMemo(
    () =>
      documents.map((doc) => {
        const status = resolveLifecycle(doc.lifecycleStatus, doc.status ?? 'parsed');
        return {
          id: doc.id,
          sourceStored: doc.status === 'stored_for_review',
          name: doc.name,
          type: labelType(doc.type || 'PDF'),
          structuredFamily: doc.type === 'budget' || doc.type === 'schedule' ? doc.type : null,
          canReextract: doc.type === 'budget' && /\.xlsx$/i.test(doc.name) &&
            ['analyzed', 'analysis_pending', 'review_required', 'failed_retryable'].includes(status),
          status,
          statusDetail: doc.statusDetail,
          processingFailure: doc.processingFailure,
          retryInProgress: doc.retryInProgress,
          // The backend is authoritative on whether Retry is honest for this
          // lifecycle state (#712); fall back to the old polling-status
          // heuristic only for payloads that predate the field.
          retryable:
            doc.processingFailure?.retryable ??
            doc.retryable ??
            !(['processing', 'parsed', 'analyzed', 'parsed_pending_analysis'] as string[]).includes(
              doc.status ?? 'parsed',
            ),
          // B1: a contract with a selective review is analysed and decided per finding; never "pending approval".
          selectiveLabel:
            status === 'review_required' && byDocument.has(doc.id)
              ? selectiveStatusLabel(byDocument.get(doc.id)?.pendingDecisions)
              : null,
          reviewCount: doc.reviewCount,
          // A single stable pending review deep-links straight to it; more
          // than one (or an unknown count) routes to the project's review
          // queue instead of guessing which item to open.
          reviewHref:
            status === 'review_required'
              ? doc.reviewItemId
                ? `/projects/${projectId}/review?itemId=${doc.reviewItemId}`
                : `/projects/${projectId}/review`
              : undefined,
          uploadedAt: doc.uploadedAt,
          size: doc.fileSize && doc.fileSize > 0 && doc.fileSize < 1024
            ? '<1 KB'
            : formatFileSize(doc.fileSize),
        };
      }),
    [documents, projectId, byDocument]
  );

  const typeOptions = useMemo(
    () => sortedUniqueTypes(rows),
    [rows]
  );

  const filteredRows = useMemo(
    () =>
      rows.filter((row) => {
        const matchesSearch = row.name.toLowerCase().includes(searchQuery.toLowerCase());
        const matchesType = typeFilter === 'all' || row.type === typeFilter;
        const matchesStatus = statusFilter === 'all' || row.status === statusFilter;
        return matchesSearch && matchesType && matchesStatus;
      }),
    [rows, searchQuery, typeFilter, statusFilter]
  );

  const analyzedCount = rows.filter((row) => row.status === 'analyzed').length;
  const awaitingAnalysisCount = rows.filter(
    (row) => row.status === 'parsed' || row.status === 'analysis_pending',
  ).length;
  const inProgressCount = rows.filter(
    (row) => row.status === 'uploaded' || row.status === 'processing',
  ).length;
  // Terminal failed analysis is an error/attention state even if parsing succeeded.
  const errorCount = rows.filter(
    (row) => row.processingFailure || row.status === 'error' || row.status === 'failed_retryable',
  ).length;
  const hasBackendDocuments = rows.length > 0;
  const hasInFlightDocuments = documents.some(isDocumentProcessingInFlight);

  // Un fallo al refrescar no puede borrar una lista que ya se leyó, aunque esté vacía:
  // desmontaría el diálogo de subida y los archivos pendientes.
  const listUnavailable = loading || (error !== null && !hasData);
  const reloadDocumentList = async () => {
    setRetryingList(true);
    try {
      await refetch();
    } catch {
      // El hook ya deja el motivo en `error`: aquí solo se evita que el rechazo se escape.
    } finally {
      setRetryingList(false);
    }
  };
  const readFeedback = loading ? (
    <DocumentReadFeedback state="loading" />
  ) : error ? (
    <DocumentReadFeedback
      state="error"
      error={error}
      hasPreviousList={hasData}
      retrying={retryingList}
      onRetry={() => void reloadDocumentList()}
    />
  ) : null;
  const header = (
    <div className="flex flex-col gap-4 xl:flex-row xl:items-start xl:justify-between">
      <div className="space-y-1">
        <Button
          variant="outline"
          size="sm"
          onClick={() => router.push(`/projects/${projectId}`)}
          className="mb-2 rounded-xl bg-background/95 shadow-sm"
        >
          <ArrowLeft className="mr-2 h-4 w-4" />
          Volver al proyecto
        </Button>
        <h1 className="text-3xl font-bold tracking-tight">Documentos</h1>
        <p className="text-muted-foreground">Proyecto: {projectName}</p>
        {!listUnavailable ? (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="rounded-full border bg-background/95 px-3 py-1 text-xs font-medium text-foreground shadow-sm">
              {rows.length} documentos en total
            </span>
            <span className="rounded-full border bg-background/95 px-3 py-1 text-xs text-muted-foreground shadow-sm">
              {analyzedCount} analizados
            </span>
          </div>
        ) : null}
      </div>
      {!listUnavailable ? (
        <Button className="rounded-xl shadow-sm" onClick={() => handleOpenUploadDialog()}>
          <Upload className="mr-2 h-4 w-4" />
          Subir documento
        </Button>
      ) : null}
    </div>
  );
  if (listUnavailable) {
    return <div className="space-y-6" data-testid="documents-page">{header}{readFeedback}</div>;
  }

  return (
    <div className="space-y-6" data-testid="documents-page">
      {header}
      {readFeedback}

      {hasInFlightDocuments ? (
        <AnalysisProgressTracker projectId={projectId} />
      ) : null}

      <TripletChecklist
        documents={documents}
        selective={selective}
        pendingDecisions={pendingDecisions}
        coherenceHref={`/projects/${projectId}/coherence`}
        onUploadType={handleOpenUploadDialog}
        onEvaluateCoherence={() => void evaluateCoherence()}
        evaluatePending={isEvaluating}
      />

      {/* The fourth ACC-01 source is distinct from the Coherence triplet. */}
      <section className="flex flex-col gap-3 rounded-2xl border bg-card/80 p-4 shadow-sm sm:flex-row sm:items-center sm:justify-between" data-testid="technical-specification-slot">
        <div className="flex items-start gap-3">
          <FileText className="mt-1 h-5 w-5 text-muted-foreground" aria-hidden="true" />
          <div>
            <h2 className="text-sm font-semibold">Especificación técnica</h2>
            <p className="text-sm text-muted-foreground">
              Cuarta fuente del proyecto, para los requisitos técnicos. Es independiente de la tríada contrato–presupuesto–cronograma que se usa para la coherencia.
            </p>
          </div>
        </div>
        {hasTechnicalSpecification ? (
          <Badge variant="outline" data-testid="technical-specification-present">En el registro de documentos</Badge>
        ) : (
          <Button type="button" variant="outline" className="rounded-xl" onClick={() => handleOpenUploadDialog('technical_spec')}>
            <Upload className="mr-2 h-4 w-4" />
            Subir especificación técnica
          </Button>
        )}
      </section>

      {/* Upload Dialog */}
      <Dialog
        open={uploadDialogOpen}
        onOpenChange={(open) => {
          setUploadDialogOpen(open);
          if (!open) {
            setDefaultUploadType(null);
          }
        }}
      >
        <DialogContent
          className="gap-5 bg-card p-6 text-card-foreground sm:max-w-[680px] sm:rounded-[28px]"
          data-testid="documents-upload-dialog-shell"
        >
          <DialogHeader className="rounded-[24px] border border-border/70 bg-muted/70 px-5 py-5">
            <DialogTitle>Subir documentos</DialogTitle>
            <DialogDescription>
              Los archivos se asociarán a{" "}
              <span className="font-medium text-foreground">{projectName}</span> y
              aparecerán en el registro de documentos cuando se pongan en cola. Elige el tipo de cada archivo antes
              de subirlo: contrato, presupuesto, cronograma o especificación.
            </DialogDescription>
            <div className="mt-3 flex flex-wrap gap-2">
              <span className="rounded-full border bg-background px-3 py-1 text-xs font-medium text-foreground shadow-sm">
                PDF, DOCX, XLSX, BC3
              </span>
              <span className="rounded-full border bg-background px-3 py-1 text-xs text-muted-foreground shadow-sm">
                Máximo 50 MB por archivo
              </span>
            </div>
          </DialogHeader>
          <DocumentUploadDropzone
            projectId={projectId}
            maxFileSizeBytes={50 * 1024 * 1024}
            defaultType={defaultUploadType ?? undefined}
            onUploadComplete={handleUploadComplete}
            onPartialUploadAccepted={() => refetch()}
          />
        </DialogContent>
      </Dialog>

      {/* Upload New Version Dialog */}
      <Dialog
        open={versionTarget !== null}
        onOpenChange={(open) => {
          if (!open && !isUploadingVersion) {
            setVersionTarget(null);
            setVersionFile(null);
          }
        }}
      >
        <DialogContent className="bg-card p-6 text-card-foreground sm:max-w-[480px] sm:rounded-2xl" data-testid="document-new-version-dialog">
          <DialogHeader className="rounded-2xl border bg-muted/70 px-4 py-4">
            <DialogTitle>Subir una nueva versión de {versionTarget?.name}</DialogTitle>
            <DialogDescription>
              El documento mantiene su identidad. Las versiones anteriores se conservan como revisiones que no se pueden modificar, y la nueva
              versión se procesa de nuevo antes de que sus cambios aparezcan en ¿Qué cambió?.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <label className="text-sm font-medium" htmlFor="document-new-version-file">
              Archivo de la nueva versión
            </label>
            <Input
              id="document-new-version-file"
              type="file"
              data-testid="document-new-version-input"
              onChange={(event) => setVersionFile(event.target.files?.[0] ?? null)}
            />
          </div>
          <DialogFooter className="gap-2 rounded-2xl border bg-background/80 px-4 py-4">
            <Button
              variant="outline"
              disabled={isUploadingVersion}
              onClick={() => {
                setVersionTarget(null);
                setVersionFile(null);
              }}
            >
              Cancelar
            </Button>
            <Button
              disabled={!versionFile || isUploadingVersion}
              onClick={() => void handleUploadNewVersion()}
            >
              {isUploadingVersion ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
              Subir nueva versión
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={trustTarget !== null}
        onOpenChange={(open) => {
          if (!open && !isRequestingTrust) setTrustTarget(null);
        }}
      >
        <DialogContent className="bg-card p-6 text-card-foreground sm:max-w-[480px] sm:rounded-2xl" data-testid="document-request-trust-dialog">
          <DialogHeader className="rounded-2xl border bg-muted/70 px-4 py-4">
            <DialogTitle>Pedir validación del documento {trustTarget?.name}</DialogTitle>
            <DialogDescription>
              Esto pide a una persona que decida si la versión actual de este archivo es una fuente aprobada.
              Nada se da por bueno hasta que una persona lo apruebe en la cola de revisión, y esa aprobación no
              aprueba costes, fechas, una línea base del WBS, la salud del proyecto ni la coherencia.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2 rounded-2xl border bg-background/80 px-4 py-4">
            <Button variant="outline" disabled={isRequestingTrust} onClick={() => setTrustTarget(null)}>
              Cancelar
            </Button>
            <Button
              disabled={isRequestingTrust}
              data-testid="document-request-trust-confirm"
              onClick={() => void handleRequestTrust()}
            >
              {isRequestingTrust ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
              Pedir validación
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={reextractTarget !== null}
        onOpenChange={(open) => {
          if (!open && !isReextracting) {
            setReextractTarget(null);
            setReextractResult(null);
          }
        }}
      >
        <DialogContent className="bg-card p-6 text-card-foreground sm:max-w-[520px] sm:rounded-2xl" data-testid="document-reextract-dialog">
          <DialogHeader className="rounded-2xl border bg-muted/70 px-4 py-4">
            <DialogTitle>Actualizar partidas del Excel de {reextractTarget?.name}</DialogTitle>
            <DialogDescription>
              Vuelve a leer el Excel original de la versión actual y comprueba que no ha cambiado.
              Solo actualiza las partidas extraídas de ese archivo. No crea ningún documento ni versión, no repite el análisis
              y no cambia ninguna decisión de revisión.
            </DialogDescription>
          </DialogHeader>
          {reextractResult ? (
            <dl className="space-y-1 rounded-2xl border bg-background/80 px-4 py-3 text-sm" data-testid="document-reextract-result">
              <div className="flex justify-between"><dt>Filas antes</dt><dd>{reextractResult.units_before}</dd></div>
              <div className="flex justify-between"><dt>Filas después</dt><dd>{reextractResult.units_after}</dd></div>
              <div className="flex justify-between"><dt>Cambiado</dt><dd>{reextractResult.changed ? 'sí' : 'no'}</dd></div>
              <div className="flex justify-between gap-4"><dt>Añadidas</dt><dd>{reextractResult.added_locators.join(', ') || 'ninguna'}</dd></div>
              <div className="flex justify-between gap-4"><dt>Eliminadas</dt><dd>{reextractResult.removed_locators.join(', ') || 'ninguna'}</dd></div>
              <div className="flex justify-between gap-4"><dt>SHA-256</dt><dd className="break-all">{reextractResult.blob_hash}</dd></div>
            </dl>
          ) : null}
          <DialogFooter className="gap-2 rounded-2xl border bg-background/80 px-4 py-4">
            <Button
              variant="outline"
              disabled={isReextracting}
              onClick={() => {
                setReextractTarget(null);
                setReextractResult(null);
              }}
            >
              {reextractResult ? 'Cerrar' : 'Cancelar'}
            </Button>
            {reextractResult ? null : (
              <Button
                disabled={isReextracting}
                data-testid="document-reextract-confirm"
                onClick={() => void handleReextractSource()}
              >
                {isReextracting ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                Actualizar partidas del Excel
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete Confirmation Dialog */}
      <Dialog open={deleteDialogOpen} onOpenChange={(open) => {
        if (!isDeleting) {
          setDeleteDialogOpen(open);
          if (!open) setDocumentToDelete(null);
        }
      }}>
        <DialogContent className="bg-card p-6 text-card-foreground sm:max-w-[425px] sm:rounded-2xl">
          <DialogHeader className="rounded-2xl border bg-muted/70 px-4 py-4">
            <DialogTitle>Eliminar documento</DialogTitle>
            <DialogDescription>
              ¿Seguro que quieres eliminar «{documentToDelete?.name}»? Esta acción no se puede deshacer.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2 rounded-2xl border bg-background/80 px-4 py-4">
            <Button
              className="rounded-xl"
              variant="outline"
              onClick={() => {
                setDeleteDialogOpen(false);
                setDocumentToDelete(null);
              }}
              disabled={isDeleting}
            >
              Cancelar
            </Button>
            <Button
              className="rounded-xl"
              variant="destructive"
              onClick={handleDeleteConfirm}
              disabled={isDeleting}
            >
              {isDeleting ? (
                <>
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  Eliminando...
                </>
              ) : (
                'Eliminar'
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <section className="rounded-2xl border bg-card/80 p-4 shadow-sm">
        <div
          className="flex flex-wrap items-center gap-3 rounded-2xl border bg-background/70 p-3 shadow-sm"
          data-testid="documents-filter-toolbar"
        >
          <div className="relative min-w-[260px] flex-1">
            <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              placeholder="Buscar documentos..."
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              className="h-11 rounded-xl border-border/80 bg-background/95 pl-9"
            />
          </div>
          <Select value={typeFilter} onValueChange={setTypeFilter}>
            <SelectTrigger className="h-11 w-full min-w-[180px] rounded-xl border-border/80 bg-background/95 shadow-sm sm:w-[200px]">
              <SelectValue placeholder="Todos los tipos" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">Todos los tipos</SelectItem>
              {typeOptions.map((type) => (
                <SelectItem key={type} value={type}>
                  {type}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={statusFilter} onValueChange={setStatusFilter}>
            <SelectTrigger className="h-11 w-full min-w-[180px] rounded-xl border-border/80 bg-background/95 shadow-sm sm:w-[200px]">
              <SelectValue placeholder="Todos los estados" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">Todos los estados</SelectItem>
              {LIFECYCLE_ORDER.map((lifecycle) => (
                <SelectItem key={lifecycle} value={lifecycle}>
                  {LIFECYCLE_LABELS[lifecycle]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div
          className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-border/60 pt-4"
          data-testid="documents-results-summary"
        >
          <div className="flex flex-wrap items-center gap-2">
            {typeFilter !== 'all' ? (
              <span className="rounded-full border bg-background/95 px-3 py-1 text-xs text-foreground shadow-sm">
                Tipo: {typeFilter}
              </span>
            ) : null}
            {statusFilter !== 'all' ? (
              <span className="rounded-full border bg-background/95 px-3 py-1 text-xs text-foreground shadow-sm">
                Estado: {isLifecycleStatus(statusFilter) ? LIFECYCLE_LABELS[statusFilter] : statusFilter}
              </span>
            ) : null}
          </div>
          <span className="text-xs text-muted-foreground">
            Mostrando {filteredRows.length} de {rows.length} documentos
          </span>
        </div>
      </section>

      <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-5">
        <section className="rounded-2xl border bg-background/90 p-4 shadow-sm" aria-label="Total de documentos">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-muted-foreground">Total de documentos</p>
          <p className="mt-3 text-2xl font-semibold tracking-tight text-foreground">{rows.length}</p>
        </section>
        <section className="rounded-2xl border border-green-200 bg-green-50/40 p-4 shadow-sm" aria-label="Analizados">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-green-800">Analizados</p>
          <p className="mt-3 text-2xl font-semibold tracking-tight text-green-700">{analyzedCount}</p>
        </section>
        <section className="rounded-2xl border border-slate-200 bg-slate-50/60 p-4 shadow-sm" aria-label="Pendientes de análisis">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-slate-700">Pendientes de análisis</p>
          <p className="mt-3 text-2xl font-semibold tracking-tight text-slate-900">{awaitingAnalysisCount}</p>
        </section>
        <section className="rounded-2xl border border-blue-200 bg-blue-50/40 p-4 shadow-sm" aria-label="Subidos o en proceso">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-blue-800">Subidos / en proceso</p>
          <p className="mt-3 text-2xl font-semibold tracking-tight text-blue-700">{inProgressCount}</p>
        </section>
        <section className="rounded-2xl border border-red-200 bg-red-50/40 p-4 shadow-sm" aria-label="Errores">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-red-800">Errores</p>
          <p className="mt-3 text-2xl font-semibold tracking-tight text-red-700">{errorCount}</p>
        </section>
      </div>

      <div className="overflow-hidden rounded-2xl border bg-card shadow-sm" data-testid="documents-list">
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead className="border-b bg-muted/30">
              <tr>
                <th className="px-4 py-4 text-left text-xs font-semibold uppercase tracking-[0.16em] text-muted-foreground">Documento</th>
                <th className="px-4 py-4 text-left text-xs font-semibold uppercase tracking-[0.16em] text-muted-foreground">Tipo</th>
                <th className="px-4 py-4 text-left text-xs font-semibold uppercase tracking-[0.16em] text-muted-foreground">Estado</th>
                <th className="px-4 py-4 text-left text-xs font-semibold uppercase tracking-[0.16em] text-muted-foreground">Tamaño</th>
                <th className="px-4 py-4 text-left text-xs font-semibold uppercase tracking-[0.16em] text-muted-foreground">Fecha de subida</th>
                <th className="px-4 py-4 text-right text-xs font-semibold uppercase tracking-[0.16em] text-muted-foreground">Acciones</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {filteredRows.length > 0 ? (
                filteredRows.map((doc) => {
                  const retryIsActive = !doc.sourceStored && (doc.retryInProgress || retryingDocumentId === doc.id);
                  const displayedStatus = retryIsActive ? 'processing' : doc.status;
                  const StatusIcon = getStatusIcon(displayedStatus);
                  const failureTitle = doc.processingFailure || doc.status === 'error' || doc.status === 'failed_retryable'
                    ? processingFailureTitle(doc.processingFailure?.code, doc.statusDetail)
                    : undefined;
                  const retryButton = !doc.sourceStored && doc.retryable && !doc.retryInProgress ? (
                    <Button
                      variant="outline"
                      size="sm"
                      aria-label={`Reintentar el procesamiento de ${doc.name}`}
                      className="rounded-xl bg-background/95 shadow-sm"
                      disabled={retryingDocumentId !== null}
                      onClick={() => void handleRetryProcessing(doc.id)}
                    >
                      {retryingDocumentId === doc.id ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <RefreshCw className="h-4 w-4" />
                      )}
                      <span>{retryingDocumentId === doc.id ? 'Reintentando…' : 'Reintentar'}</span>
                    </Button>
                  ) : null;
                  return (
                    <tr key={doc.id} className="transition-colors hover:bg-muted/20" data-testid={`document-row-${doc.id}`}>
                      <td className="px-4 py-4">
                        <Link
                          href={`/projects/${projectId}/evidence?documentId=${doc.id}`}
                          className="flex items-center gap-3"
                        >
                          <div className="rounded-xl border bg-background/95 p-2 shadow-sm">
                            <FileText className="h-5 w-5" />
                          </div>
                          <div>
                            <div className="font-medium text-foreground hover:text-primary" data-testid="document-name">{doc.name}</div>
                          </div>
                        </Link>
                      </td>
                      <td className="px-4 py-4">
                        <Badge variant="outline" className="rounded-full bg-background/95 shadow-sm" data-testid="document-type">{doc.type}</Badge>
                      </td>
                      <td className="px-4 py-4">
                        <Badge
                          variant="outline"
                          className={`rounded-full shadow-sm ${getStatusColor(displayedStatus)}`}
                          data-testid="document-status-badge"
                        >
                          <StatusIcon className="mr-1 h-3 w-3" />
                          {retryIsActive ? 'Procesando…' : doc.sourceStored ? 'Fuente guardada' : failureTitle ?? doc.selectiveLabel ?? LIFECYCLE_LABELS[doc.status]}
                        </Badge>
                        {retryIsActive ? (
                          <div className="mt-1 max-w-[220px] text-xs text-muted-foreground" data-testid="document-status-detail">
                            {!doc.retryInProgress ? 'Solicitando el reintento…' : doc.status === 'uploaded'
                              ? 'Se ha solicitado el reintento. Aún no ha empezado.'
                              : 'El documento se está procesando de nuevo.'}
                            {retryButton && <div className="mt-2">{retryButton}</div>}
                          </div>
                        ) : doc.processingFailure ? (
                          <div className="mt-2 min-w-52 max-w-72 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-950 dark:border-red-800 dark:bg-red-950/70 dark:text-red-100" data-testid="document-processing-failure">
                            <p className="font-medium">{failureTitle ?? 'No se pudo procesar'}</p>
                            <p className="mt-1">{doc.processingFailure.message}</p>
                            {doc.processingFailure.failed_at && (
                              <time dateTime={doc.processingFailure.failed_at} className="mt-1 block text-xs">
                                {new Date(doc.processingFailure.failed_at).toLocaleString('es-ES', {
                                  dateStyle: 'medium', timeStyle: 'short',
                                })}
                              </time>
                            )}
                            {retryButton && <div className="mt-2">{retryButton}</div>}
                          </div>
                        ) : doc.statusDetail ? (
                          <p className="mt-1 max-w-[220px] text-xs text-muted-foreground" data-testid="document-status-detail">
                            {localizeStatusDetail(doc.statusDetail, doc.status === 'error' || doc.status === 'failed_retryable'
                              ? 'El procesamiento no se completó.'
                              : undefined)}
                          </p>
                        ) : null}
                      </td>
                      <td className="px-4 py-4 text-sm text-muted-foreground">{doc.size}</td>
                      <td className="px-4 py-4 text-sm text-muted-foreground" data-testid="document-date">
                        {doc.uploadedAt ? new Date(doc.uploadedAt).toLocaleDateString('es-ES') : '-'}
                      </td>
                      <td className="px-4 py-4">
                        <div className="flex flex-wrap items-center justify-end gap-2">
                          {(doc.statusDetail?.startsWith('Partial N4 findings') ||
                            doc.statusDetail?.startsWith('An earlier N4 execution')) && (
                            <Button variant="outline" size="sm" asChild>
                              <Link href={`/projects/${projectId}/documents/${doc.id}/n4-findings`}
                                data-testid="document-n4-readonly-cta">
                                Ver hallazgos parciales
                              </Link>
                            </Button>
                          )}
                          {doc.reviewHref && (
                            <Button
                              variant="outline"
                              size="sm"
                              asChild
                              className="rounded-xl bg-background/95 shadow-sm"
                            >
                              <Link
                                href={doc.reviewHref}
                                aria-label={
                                  doc.reviewCount && doc.reviewCount > 1
                                    ? `Abrir la cola de revisión de ${doc.name}`
                                    : `Revisar ${doc.name}`
                                }
                                data-testid="document-review-cta"
                              >
                                <Eye className="mr-1 h-4 w-4" />
                                {doc.reviewCount && doc.reviewCount > 1
                                  ? `Revisar (${doc.reviewCount})`
                                  : 'Revisar'}
                              </Link>
                            </Button>
                          )}
                          {!doc.processingFailure && !retryIsActive && retryButton}
                          {doc.structuredFamily && canManageDocuments ? (
                            <Button
                              variant="outline"
                              size="sm"
                              aria-label={`Pedir validación del documento ${doc.name}`}
                              data-testid="document-request-trust"
                              className="rounded-xl bg-background/95 shadow-sm"
                              onClick={() => setTrustTarget({ id: doc.id, name: doc.name })}
                            >
                              <ShieldCheck className="mr-1 h-4 w-4" />
                              Pedir validación
                            </Button>
                          ) : null}
                          {doc.canReextract && canManageDocuments ? (
                            <Button
                              variant="outline"
                              size="sm"
                              aria-label={`Actualizar partidas del Excel de ${doc.name}`}
                              data-testid="document-reextract-source"
                              className="rounded-xl bg-background/95 shadow-sm"
                              onClick={() => {
                                setReextractResult(null);
                                setReextractTarget({ id: doc.id, name: doc.name });
                              }}
                            >
                              <ListRestart className="mr-1 h-4 w-4" />
                              Actualizar partidas del Excel
                            </Button>
                          ) : null}
                          <Button
                            variant="outline"
                            size="sm"
                            aria-label={`Subir una nueva versión de ${doc.name}`}
                            className="rounded-xl bg-background/95 shadow-sm"
                            onClick={() => {
                              setVersionFile(null);
                              setVersionTarget({ id: doc.id, name: doc.name });
                            }}
                          >
                            <Upload className="h-4 w-4" />
                          </Button>
                          <Button
                            variant="outline"
                            size="sm"
                            aria-label={`Eliminar ${doc.name}`}
                            className="rounded-xl bg-background/95 text-destructive shadow-sm hover:bg-destructive/10 hover:text-destructive"
                            onClick={() => handleDeleteClick(doc.id, doc.name)}
                          >
                            <Trash2 className="h-4 w-4" />
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              ) : (
                <tr>
                  <td colSpan={6} className="px-4 py-8 text-center text-muted-foreground">
                    {hasBackendDocuments
                      ? 'Ningún documento coincide con los filtros actuales'
                      : 'Aún no has subido documentos. Sube el contrato para iniciar la revisión.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
