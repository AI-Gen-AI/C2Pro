/**
 * Test Suite ID: TS-FRT-COV-002 / TASK-FRT-132..135
 * API utilities and helpers
 * Centralized API functions for data fetching
 */

import type { Alert } from "@/types/project";
import type { AlertResponse, DocumentListResponse } from "@/types/backend";
import type { Highlight, Rectangle } from "@/types/highlight";
import { env } from "@/config/env";
import type {
  ApprovalResponse,
  ApprovalStatus,
  DocumentType,
} from "@/lib/api/generated/models";
import { reviewResourceApiV1ApprovalsResourceTypeResourceIdPatch } from "@/lib/api/generated/approvals/approvals";
import { createHighlight, getHighlightColor } from "@/types/highlight";
import { apiClient, handleAuthErrorStatus } from "./client";
import {
  AuthContextChangedError,
  explicitCredentialsMatchSession,
  getAuthContextKey,
  refreshAuthToken,
} from "./auth-refresh";

/**
 * Processed entity type for document analysis
 */
export interface ProcessedEntity {
  id: string;
  type: "stakeholder" | "wbs" | "bom" | "clause";
  text: string;
  page: number | null;
  confidence: number | null;
  metadata?: Record<string, unknown>;
}

interface EvidenceLocation {
  bbox: [number, number, number, number] | null;
  normalized?: boolean;
  page_number: number | null;
}

export interface EvidenceHistoryEvent {
  id: string;
  title: string;
  detail: string;
  occurredAt: string;
  sourceType?: string | null;
  sourceId?: string | null;
}

export interface RelationshipExplanationCitation {
  clauseId: string;
  clauseCode: string;
  label: string;
  page: number | null;
  reason: string;
}

export interface DocumentRelationshipExplanation {
  summary: string;
  strongestCluster: string;
  reviewPriority: string;
  latestSignal: string;
  citations: RelationshipExplanationCitation[];
}

export interface AlertRuleConfig {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  threshold: number;
  severity: "Critical" | "High" | "Medium";
}

export interface AlertSubscriptionConfig {
  emailEnabled: boolean;
  emailAddress: string;
  slackEnabled: boolean;
  slackChannel: string;
}

export interface AlertWorkspaceSettings {
  rules: AlertRuleConfig[];
  subscriptions: AlertSubscriptionConfig | null;
}

export interface BulkResolveAlertsRequest {
  alertIds: string[];
  resolution: string;
  rootCause?: string | null;
}

export interface BulkResolveAlertsResponse {
  processedCount: number;
  status: string;
  alertIds: string[];
}

/**
 * Fetch alerts for a specific document
 */
export async function getDocumentAlerts(documentId: string): Promise<Alert[]> {
  const response = await apiClient.get<{
    items: AlertResponse[];
    total: number;
  }>("/alerts/tenant", {
    params: { document_id: documentId },
  });
  return response.data.items;
}

/**
 * Create PDF highlights from alert data
 */
export function createHighlightsFromAlerts(alerts: Alert[]): Highlight[] {
  return alerts.flatMap((alert) => {
    const evidence = extractEvidenceLocation(alert);
    if (!evidence) return [];

    const rect: Rectangle = {
      top: evidence.bbox[1],
      left: evidence.bbox[0],
      width: evidence.bbox[2],
      height: evidence.bbox[3],
      normalized: evidence.normalized,
    };

    return [
      createHighlight(
        alert.id,
        evidence.page_number,
        [rect],
        severityToColor(alert.severity),
        alert.title,
      ),
    ];
  });
}

/**
 * Fetch entities extracted from a document
 */
export async function getDocumentEntities(
  documentId: string,
): Promise<ProcessedEntity[]> {
  const response = await apiClient.get<ProcessedEntity[]>(
    `/documents/${documentId}/entities`,
  );
  return response.data;
}

/**
 * Create PDF highlights from extracted entities
 * Maps extracted entities with evidence locations to PDF highlights
 */
export function createHighlightsFromEntities(
  entities: ProcessedEntity[],
): Highlight[] {
  return entities.flatMap((entity) => {
    const evidence = parseEvidenceLocation(entity.metadata?.evidence_location);
    if (!evidence) return [];
    const page = evidence.page_number ?? entity.page;
    if (page === null) return [];

    const rects: Rectangle[] = evidence?.bbox
      ? [
          {
            left: evidence.bbox[0],
            top: evidence.bbox[1],
            width: evidence.bbox[2],
            height: evidence.bbox[3],
            normalized: evidence.normalized,
          },
        ]
      : [];

    return [
      createHighlight(
        entity.id,
        page,
        rects,
        entity.confidence === null ? "gray" : getHighlightColor(entity.confidence * 100),
        entity.text,
      ),
    ];
  });
}

/**
 * Paginated document list response from API
 */
interface PaginatedDocumentListResponse {
  items: DocumentListResponse[];
  total_count: number;
  skip: number;
  limit: number;
}

/**
 * Fetch documents for a specific project
 */
export async function getProjectDocuments(
  projectId: string,
): Promise<DocumentListResponse[]> {
  const response = await apiClient.get<PaginatedDocumentListResponse>(
    `/projects/${projectId}/documents`,
  );
  // API returns paginated response with items array
  return response.data.items;
}

/**
 * Resolve the base URL for direct-to-backend file uploads.
 *
 * Uploads MUST bypass the Next.js/Vercel `/api` proxy: Vercel serverless
 * functions cap the request body at ~4.5MB, so a normal document (the modal
 * allows up to 50MB) is rejected with HTTP 413 before it ever reaches the
 * backend. The backend exposes its absolute URL via `/api/runtime/backend-url`
 * (TASK-FRT-170); we POST straight there — CORS already allows c2pro.io. If no
 * absolute URL is configured (e.g. pure local dev without BACKEND_URL), fall
 * back to the same-origin proxy, where the size limit does not apply locally.
 */
async function resolveUploadBaseUrl(): Promise<string> {
  // In UAT/production with a configured absolute API base, the backend URL is
  // already known. Avoid the optional same-origin runtime lookup, which is not
  // mounted on some Vercel preview deployments and otherwise creates a 404.
  if (/^https?:\/\//i.test(env.API_BASE_URL)) {
    return env.API_BASE_URL;
  }

  try {
    const res = await fetch("/api/runtime/backend-url", { cache: "no-store" });
    if (res.ok) {
      const data = (await res.json()) as { apiBaseUrl?: string | null };
      if (data.apiBaseUrl && /^https?:\/\//i.test(data.apiBaseUrl)) {
        return data.apiBaseUrl;
      }
    }
  } catch {
    // Network/parse failure — fall back to the proxy below.
  }
  return env.API_BASE_URL;
}

/** Cuántas veces se pregunta al servidor si la subida llegó antes de darla por fallida. */
const UPLOAD_RECONCILE_ATTEMPTS = 4;
/** Espera entre consultas: el servidor puede tardar unos segundos en guardar el documento. */
const UPLOAD_RECONCILE_DELAY_MS = 1_200;

/**
 * Tope de cuerpo del proxy del mismo origen (funciones serverless de Vercel, ~4,5 MB). Por encima
 * de esto la subida tiene que ir directa al backend, y entonces depende de que su CORS permita el
 * origen del frontend.
 */
export const PROXY_UPLOAD_MAX_BYTES = 4 * 1024 * 1024;

/** Lo que se le dice a la persona cuando la subida no se pudo confirmar. Nunca en inglés. */
export const UPLOAD_UNCONFIRMED_MESSAGE =
  "No se pudo completar la subida: el servidor no respondió y el archivo no aparece en el registro del proyecto. Inténtalo de nuevo.";

/**
 * Lo que se le dice cuando NO se puede comprobar el registro: sin comprobación fiable no se puede
 * afirmar ni que la subida llegó ni que falló, y reintentar a ciegas duplicaría el documento.
 */
export const UPLOAD_UNKNOWN_STATE_MESSAGE =
  "No sabemos si la subida llegó: el servidor no respondió y no hemos podido comprobar el registro del proyecto. Revisa la lista de documentos antes de volver a subir el archivo.";

/** El registro se lee por páginas: la lista del backend no tiene orden ni filtro por nombre. */
const UPLOAD_REGISTER_PAGE_SIZE = 100;
const UPLOAD_REGISTER_MAX_PAGES = 10;

type UploadedDocumentSummary = {
  id: string;
  filename: string;
  document_type?: string | null;
  file_size_bytes?: number | null;
};

function waitForReconciliation(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * Los documentos del proyecto, leídos con la misma identidad y el mismo camino que la subida.
 * `null` cuando no se pudo leer: entonces no se reconcilia nada, porque sin la lista no se puede
 * distinguir un documento recién guardado de uno que ya estaba.
 */
async function listProjectDocumentsForUpload(
  baseUrl: string,
  projectId: string,
  headers: Record<string, string>,
): Promise<UploadedDocumentSummary[] | null> {
  const documents: UploadedDocumentSummary[] = [];
  try {
    for (let page = 0; page < UPLOAD_REGISTER_MAX_PAGES; page += 1) {
      const query = `skip=${page * UPLOAD_REGISTER_PAGE_SIZE}&limit=${UPLOAD_REGISTER_PAGE_SIZE}`;
      const response = await fetch(`${baseUrl}/projects/${projectId}/documents?${query}`, {
        headers,
        cache: "no-store",
      });
      if (!response.ok) {
        return null;
      }
      const payload = (await response.json()) as {
        items?: UploadedDocumentSummary[];
        total_count?: number;
      };
      const items = payload.items ?? [];
      documents.push(...items);
      const total = typeof payload.total_count === "number" ? payload.total_count : null;
      const reachedEnd = items.length < UPLOAD_REGISTER_PAGE_SIZE;
      if (reachedEnd || (total !== null && documents.length >= total)) {
        break;
      }
    }
    return documents;
  } catch {
    return null;
  }
}

/**
 * El navegador perdió la respuesta de la subida (un `fetch` que se rechaza sin código HTTP,
 * «Failed to fetch»). El servidor pudo aceptarla y guardar el archivo igualmente, así que no se
 * puede afirmar que falló: se pregunta al servidor por el documento que esa subida habría creado.
 * Devuelve el documento sólo si es nuevo respecto de la foto tomada antes de subir, con el mismo
 * nombre y el mismo tamaño; si no aparece, `null` y quien llama informa del fallo.
 */
async function reconcileUploadWithoutResponse(options: {
  registerBaseUrl: string;
  projectId: string;
  headers: Record<string, string>;
  fileName: string;
  fileSize: number;
  documentType: DocumentType;
  knownDocumentIds: Set<string>;
}): Promise<ReconcileOutcome> {
  const { registerBaseUrl, projectId, headers, fileName, fileSize, documentType, knownDocumentIds } =
    options;

  for (let attempt = 0; attempt < UPLOAD_RECONCILE_ATTEMPTS; attempt += 1) {
    await waitForReconciliation(UPLOAD_RECONCILE_DELAY_MS);
    const documents = await listProjectDocumentsForUpload(registerBaseUrl, projectId, headers);
    if (!documents) {
      continue;
    }
    const match = documents.find(
      (document) =>
        !knownDocumentIds.has(document.id) &&
        document.filename === fileName &&
        (document.document_type == null || document.document_type === documentType) &&
        (typeof document.file_size_bytes !== "number" || document.file_size_bytes === fileSize),
    );
    if (match) {
      return { kind: "found", document: { id: match.id, task_id: null } };
    }
  }

  // Se pudo leer el registro y el documento no está: la subida no llegó.
  const register = await listProjectDocumentsForUpload(registerBaseUrl, projectId, headers);
  return register ? { kind: "absent" } : { kind: "unknown" };
}

type UploadedDocument = { id: string; task_id: string | null };

type ReconcileOutcome =
  | { kind: "found"; document: UploadedDocument }
  | { kind: "absent" }
  | { kind: "unknown" };

type UploadStep =
  | { kind: "accepted"; document: UploadedDocument }
  | { kind: "response"; response: Response };

type UploadContext = {
  projectId: string;
  file: File;
  documentType: DocumentType;
  headers: Record<string, string>;
  formData: FormData;
  uploadBaseUrl: string;
  uploadUrl: string;
  knownDocuments: UploadedDocumentSummary[] | null;
};

/** El proxy del mismo origen, sólo si la aplicación lo usa (base relativa). */
function sameOriginUploadBaseUrl(): string | null {
  return /^https?:\/\//i.test(env.API_BASE_URL) ? null : env.API_BASE_URL;
}

function postUpload(
  url: string,
  headers: Record<string, string>,
  body: FormData,
): Promise<Response> {
  return fetch(url, { method: "POST", headers, body });
}

/**
 * La petición se quedó sin respuesta (red o CORS). Orden: primero se pregunta al servidor si el
 * documento existe (pudo guardarlo igualmente); si no existe y el archivo cabe, se reintenta por
 * el proxy del mismo origen, que no depende del CORS del backend. Nunca se reintenta antes de
 * comprobar: eso crearía un duplicado.
 */
async function recoverUploadWithoutResponse(
  context: UploadContext,
  canRetryThroughProxy: boolean,
  recoveryHeaders: Record<string, string>,
): Promise<UploadStep> {
  // El registro se lee por el camino que no depende del CORS del backend (el proxy del mismo
  // origen); si no hay proxy, por el mismo camino que la subida.
  const registerBaseUrl = sameOriginUploadBaseUrl() ?? context.uploadBaseUrl;

  if (context.knownDocuments === null) {
    // Sin foto previa no hay forma de distinguir el documento de esta subida de uno anterior.
    throw new Error(UPLOAD_UNKNOWN_STATE_MESSAGE);
  }

  const outcome = await reconcileUploadWithoutResponse({
    registerBaseUrl,
    projectId: context.projectId,
    headers: recoveryHeaders,
    fileName: context.file.name,
    fileSize: context.file.size,
    documentType: context.documentType,
    knownDocumentIds: new Set(context.knownDocuments.map((document) => document.id)),
  });

  if (outcome.kind === "found") {
    return { kind: "accepted", document: outcome.document };
  }
  if (outcome.kind === "unknown") {
    // No se pudo comprobar: reintentar a ciegas duplicaría el documento ya guardado.
    throw new Error(UPLOAD_UNKNOWN_STATE_MESSAGE);
  }

  const proxyBaseUrl = sameOriginUploadBaseUrl();
  if (!canRetryThroughProxy || proxyBaseUrl === null) {
    throw new Error(UPLOAD_UNCONFIRMED_MESSAGE);
  }
  try {
    const response = await postUpload(
      `${proxyBaseUrl}/projects/${context.projectId}/documents`,
      recoveryHeaders,
      context.formData,
    );
    return { kind: "response", response };
  } catch (error) {
    throw new Error(UPLOAD_UNCONFIRMED_MESSAGE, { cause: error });
  }
}

/** Un 401 de un token caducado: se refresca una vez y se repite con las mismas cabeceras. */
async function replayUploadAfterRefresh(
  context: UploadContext,
  requestKey: string,
  canRetryThroughProxy: boolean,
): Promise<UploadStep> {
  const outcome = await refreshAuthToken(requestKey);
  if (outcome.kind === "stale") {
    // The user/org changed since this upload was sent: never replay it under another identity.
    throw new AuthContextChangedError();
  }
  if (outcome.kind !== "ok") {
    return {
      kind: "response",
      response: await postUpload(context.uploadUrl, context.headers, context.formData),
    };
  }

  // El token nuevo es el que vale: la recuperación no puede ir con el caducado de context.headers.
  const refreshedHeaders = { ...context.headers, Authorization: `Bearer ${outcome.token}` };
  try {
    const response = await postUpload(context.uploadUrl, refreshedHeaders, context.formData);
    if (response.status === 401 && requestKey !== getAuthContextKey()) {
      throw new AuthContextChangedError();
    }
    return { kind: "response", response };
  } catch (error) {
    if (error instanceof AuthContextChangedError) {
      throw error;
    }
    return recoverUploadWithoutResponse(context, canRetryThroughProxy, refreshedHeaders);
  }
}

async function throwUploadFailure(
  response: Response,
  requestKey: string,
  explicitIsCurrentSession: boolean,
): Promise<never> {
  if (explicitIsCurrentSession) {
    handleAuthErrorStatus(response.status, requestKey);
  }
  if (response.status === 413) {
    throw new Error(
      "El archivo es demasiado grande para subirlo (413). Usa un archivo más pequeño.",
    );
  }
  const errorData = await response
    .json()
    .catch(() => ({ detail: `La subida falló con el código ${response.status}.` }));
  throw new Error(errorData.detail || `La subida falló con el código ${response.status}.`);
}

/**
 * Upload a document to a project.
 *
 * Sent directly to the backend (not the `/api` proxy) so large files are not
 * capped by Vercel's ~4.5MB serverless request-body limit. See
 * {@link resolveUploadBaseUrl}.
 */
export async function uploadDocument(
  projectId: string,
  file: File,
  documentType: DocumentType = "contract",
  authOverride?: {
    token?: string | null;
    tenantId?: string | null;
  },
): Promise<UploadedDocument> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("document_type", documentType);

  const { useAuthStore } = await import("@/stores/auth");
  // Capture the identity key and the credentials in ONE synchronous block, so the key always
  // describes the token/tenant that are actually sent. Nothing below re-reads the store.
  const requestKey = getAuthContextKey();
  const storeAuth = useAuthStore.getState();
  const token = authOverride?.token ?? storeAuth.token;
  const tenantId = authOverride?.tenantId ?? storeAuth.tenantId;
  // Explicit credentials are not bound to the session the key was taken from: never refresh or
  // replay them, and only let a 401 sign out if they are provably the current session's own.
  const hasExplicitCredentials = authOverride?.token != null || authOverride?.tenantId != null;
  const explicitIsCurrentSession =
    !hasExplicitCredentials || explicitCredentialsMatchSession(authOverride ?? {}, storeAuth);

  const headers: Record<string, string> = {};
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  if (tenantId) {
    headers["X-Tenant-ID"] = tenantId;
  }

  const uploadBaseUrl = await resolveUploadBaseUrl();
  const proxyBaseUrl = sameOriginUploadBaseUrl();
  const context: UploadContext = {
    projectId,
    file,
    documentType,
    headers,
    formData,
    uploadBaseUrl,
    uploadUrl: `${uploadBaseUrl}/projects/${projectId}/documents`,
    // Foto del registro ANTES de subir, por el camino que no depende del CORS del backend (el
    // proxy del mismo origen): si el navegador pierde la respuesta, el documento que haya creado
    // esta subida se reconoce por no estar en esta lista.
    knownDocuments: await listProjectDocumentsForUpload(
      proxyBaseUrl ?? uploadBaseUrl,
      projectId,
      headers,
    ),
  };
  const canRetryThroughProxy =
    proxyBaseUrl !== null &&
    uploadBaseUrl !== proxyBaseUrl &&
    file.size <= PROXY_UPLOAD_MAX_BYTES;

  let response: Response;
  try {
    response = await postUpload(context.uploadUrl, headers, formData);
  } catch {
    // Sin código HTTP: la petición no obtuvo respuesta. El servidor pudo aceptarla igualmente.
    const recovered = await recoverUploadWithoutResponse(context, canRetryThroughProxy, headers);
    if (recovered.kind === "accepted") {
      return recovered.document;
    }
    response = recovered.response;
  }

  // Expired Clerk token: refresh once and replay (FormData is re-sendable). No timeout here:
  // uploads can legitimately run long.
  if (response.status === 401 && !hasExplicitCredentials) {
    const step = await replayUploadAfterRefresh(context, requestKey, canRetryThroughProxy);
    if (step.kind === "accepted") {
      return step.document;
    }
    response = step.response;
  }

  if (!response.ok) {
    return throwUploadFailure(response, requestKey, explicitIsCurrentSession);
  }

  return response.json();
}

/**
 * Get document download URL
 */
export function getDocumentDownloadUrl(documentId: string): string {
  return `${env.API_BASE_URL}/documents/${documentId}/download`;
}

/**
 * Delete a document by ID
 */
export async function deleteDocument(documentId: string): Promise<void> {
  await apiClient.delete(`/documents/${documentId}`);
}

/**
 * Review an alert (Approve/Reject)
 */
export async function reviewAlert(
  alertId: string,
  decision: "approve" | "reject",
  comment: string = "",
): Promise<AlertResponse> {
  const response = await apiClient.post<AlertResponse>(
    `/alerts/${alertId}/review`,
    {
      decision,
      comment,
    },
  );
  return response.data;
}

export async function reviewApprovalResource(
  resourceType: string,
  resourceId: string,
  status: ApprovalStatus,
  options?: {
    correctionData?: Record<string, unknown>;
    feedbackComment?: string;
  },
): Promise<ApprovalResponse> {
  return reviewResourceApiV1ApprovalsResourceTypeResourceIdPatch(
    resourceType,
    resourceId,
    {
      status,
      correction_data: options?.correctionData,
      feedback_comment: options?.feedbackComment ?? null,
    },
  );
}

/**
 * Resolve an alert
 */
export async function resolveAlert(
  alertId: string,
  resolution: string,
  resolvedBy: string,
  rootCause?: string,
): Promise<AlertResponse> {
  const response = await apiClient.post<AlertResponse>(
    `/alerts/${alertId}/resolve`,
    {
      resolution,
      resolved_by: resolvedBy,
      root_cause: rootCause,
    },
  );
  return response.data;
}

export async function getDocumentHistory(
  documentId: string,
): Promise<EvidenceHistoryEvent[]> {
  type DocumentHistoryApiResponse = {
    document_id: string;
    items: {
      id: string;
      title: string;
      detail: string;
      occurred_at: string;
      source_type?: string | null;
      source_id?: string | null;
    }[];
  };

  const response = await apiClient.get<DocumentHistoryApiResponse>(
    `/documents/${documentId}/history`,
  );

  return response.data.items.map((item: DocumentHistoryApiResponse["items"][number]) => ({
    id: item.id,
    title: item.title,
    detail: item.detail,
    occurredAt: item.occurred_at,
    sourceType: item.source_type ?? null,
    sourceId: item.source_id ?? null,
  }));
}

export async function getDocumentRelationshipExplanation(
  documentId: string,
): Promise<DocumentRelationshipExplanation> {
  type DocumentRelationshipExplanationApiResponse = {
    document_id: string;
    summary: string;
    strongest_cluster: string;
    review_priority: string;
    latest_signal: string;
    citations: {
      clause_id: string;
      clause_code: string;
      label: string;
      page?: number | null;
      reason: string;
    }[];
  };
  type DocumentRelationshipExplanationCitationApi =
    DocumentRelationshipExplanationApiResponse["citations"][number];

  const response = await apiClient.get<DocumentRelationshipExplanationApiResponse>(
    `/documents/${documentId}/relationship-explanation`,
  );

  return {
    summary: response.data.summary,
    strongestCluster: response.data.strongest_cluster,
    reviewPriority: response.data.review_priority,
    latestSignal: response.data.latest_signal,
    citations: response.data.citations.map((citation: DocumentRelationshipExplanationCitationApi) => ({
      clauseId: citation.clause_id,
      clauseCode: citation.clause_code,
      label: citation.label,
      page: citation.page ?? null,
      reason: citation.reason,
    })),
  };
}

export async function getAlertWorkspaceSettings(): Promise<AlertWorkspaceSettings | null> {
  type AlertWorkspaceSettingsApiResponse = {
    rules: AlertRuleConfig[];
    subscriptions: AlertSubscriptionConfig | null;
  };

  const response = await apiClient.get<AlertWorkspaceSettingsApiResponse>(
    "/alerts/workspace-settings",
  );

  return {
    rules: response.data.rules ?? [],
    subscriptions: response.data.subscriptions ?? null,
  };
}

export async function saveAlertWorkspaceSettings(
  payload: AlertWorkspaceSettings,
): Promise<AlertWorkspaceSettings> {
  const response = await apiClient.put<AlertWorkspaceSettings>(
    "/alerts/workspace-settings",
    payload,
  );

  return {
    rules: response.data.rules ?? [],
    subscriptions: response.data.subscriptions ?? null,
  };
}

export async function bulkResolveAlerts(
  payload: BulkResolveAlertsRequest,
): Promise<BulkResolveAlertsResponse> {
  type BulkResolveAlertsApiResponse = {
    processed_count: number;
    status: string;
    alert_ids: string[];
  };

  const response = await apiClient.post<BulkResolveAlertsApiResponse>(
    "/alerts/bulk-resolve",
    {
      alert_ids: payload.alertIds,
      resolution: payload.resolution,
      root_cause: payload.rootCause ?? null,
    },
  );

  return {
    processedCount: response.data.processed_count,
    status: response.data.status,
    alertIds: response.data.alert_ids,
  };
}

/**
 * Update a stakeholder's details
 */
export async function updateStakeholder(
  stakeholderId: string,
  data: {
    name?: string;
    role?: string;
    company?: string;
    email?: string;
    power_score?: number;
    interest_score?: number;
    stakeholder_metadata?: Record<string, unknown>;
  },
): Promise<unknown> {
  const response = await apiClient.patch<unknown>(
    `/stakeholders/${stakeholderId}`,
    data,
  );
  return response.data;
}

/**
 * Update a WBS item
 */
export async function updateWBSItem(
  wbsId: string,
  data: {
    name?: string;
    description?: string;
    planned_start?: string;
    planned_end?: string;
    status?: string;
  },
): Promise<unknown> {
  const response = await apiClient.put<unknown>(`/procurement/wbs/${wbsId}`, data);
  return response.data;
}

/**
 * Update a BOM item
 */
export async function updateBOMItem(
  bomId: string,
  data: {
    item_name?: string;
    quantity?: number;
    unit?: string;
    unit_price?: number;
    status?: string;
  },
): Promise<unknown> {
  const response = await apiClient.put<unknown>(`/procurement/bom/${bomId}`, data);
  return response.data;
}

export function extractEvidenceLocation(alert: Alert): {
  page_number: number;
  bbox: [number, number, number, number];
  normalized?: boolean;
} | null {
  const alertAny = alert as AlertResponse;
  const direct = alertAny.evidence_location;
  const nested = alertAny.evidence_json?.evidence_location;
  const candidate = direct || nested;
  if (!candidate || !Array.isArray(candidate.bbox)) {
    return null;
  }
  const normalized =
    candidate.normalized ??
    candidate.bbox.every((value: number) => value >= 0 && value <= 1);
  return {
    page_number: candidate.page_number,
    bbox: candidate.bbox,
    normalized,
  };
}

export function parseEvidenceLocation(value: unknown): EvidenceLocation | null {
  if (!value || typeof value !== "object") {
    return null;
  }

  const candidate = value as {
    bbox?: unknown;
    normalized?: unknown;
    page_number?: unknown;
  };

  if (
    candidate.page_number !== undefined &&
    candidate.page_number !== null &&
    !(
      typeof candidate.page_number === "number" &&
      Number.isInteger(candidate.page_number) &&
      candidate.page_number >= 1
    )
  ) {
    return null;
  }

  if (
    candidate.bbox !== undefined &&
    candidate.bbox !== null &&
    !(
      Array.isArray(candidate.bbox) &&
      candidate.bbox.length === 4 &&
      candidate.bbox.every(
        (point): point is number => typeof point === "number",
      )
    )
  ) {
    return null;
  }

  const pageNumber =
    typeof candidate.page_number === "number" ? candidate.page_number : null;
  const bbox =
    Array.isArray(candidate.bbox) && candidate.bbox.length === 4
      ? ([
          candidate.bbox[0],
          candidate.bbox[1],
          candidate.bbox[2],
          candidate.bbox[3],
        ] as [number, number, number, number])
      : null;

  return {
    bbox,
    normalized:
      typeof candidate.normalized === "boolean" ? candidate.normalized : undefined,
    page_number: pageNumber,
  };
}

export function severityToColor(severity: Alert["severity"] | string | undefined): string {
  const normalized = String(severity).toLowerCase();
  switch (normalized) {
    case "critical":
      return "red";
    case "high":
      return "orange";
    case "medium":
      return "yellow";
    default:
      return "blue";
  }
}

// Re-export API client and auth utilities
export * from "./client";
export * from "./auth";
export * from "./config";
