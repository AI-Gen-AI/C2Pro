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
import { resolveDirectBackendBaseUrl } from "./direct-backend";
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

/** Tamaño de página que se pide a partir de la segunda: el máximo que acepta el endpoint. */
const DOCUMENTS_PAGE_LIMIT = 100;
/** Tope de páginas: un `total_count` que no baja nunca no puede dejar la lista girando. */
const DOCUMENTS_MAX_PAGES = 10;

/**
 * Fetch documents for a specific project
 *
 * The endpoint paginates (20 by default), so a project with more documents used to hand back only
 * the first page and every caller that looks for "the contract" could miss it. Read the pages until
 * the announced `total_count`, with a page cap.
 */
export async function getProjectDocuments(
  projectId: string,
): Promise<DocumentListResponse[]> {
  const first = await apiClient.get<PaginatedDocumentListResponse>(
    `/projects/${projectId}/documents`,
  );
  const documents = [...(first.data.items ?? [])];
  const total = first.data.total_count ?? documents.length;

  for (let page = 1; page < DOCUMENTS_MAX_PAGES && documents.length < total; page += 1) {
    const response = await apiClient.get<PaginatedDocumentListResponse>(
      `/projects/${projectId}/documents`,
      { params: { skip: documents.length, limit: DOCUMENTS_PAGE_LIMIT } },
    );
    const next = response.data.items ?? [];
    if (next.length === 0) break;
    documents.push(...next);
  }

  return documents;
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
  return resolveDirectBackendBaseUrl();
}

/**
 * Lo que se le dice a la persona cuando la subida se quedó sin respuesta.
 *
 * No se reintenta y no se da por aceptada: sin respuesta no se sabe si el servidor guardó el
 * archivo, reintentar puede crear un documento duplicado y dar por buena la subida podría atribuirse
 * el documento de otra operación con el mismo nombre. Se pide revisar la lista, que se refresca.
 */
/** Un 5xx dice que el servidor falló, no si el archivo llegó a guardarse antes de fallar. */
export const uploadUnknownStateAfterServerError = (status: number): string =>
  `No sabemos si la subida llegó: el servidor falló con el código ${status}. Revisa la lista de documentos antes de volver a subir el archivo.`;

export const UPLOAD_UNKNOWN_STATE_MESSAGE =
  "No sabemos si la subida llegó: el servidor no respondió. Revisa la lista de documentos antes de volver a subir el archivo.";

/**
 * Error con nombre propio para que la interfaz distinga «no sabemos» de un fallo con código: en el
 * primer caso se refresca el registro y no se cierra el diálogo; en el segundo se informa y ya está.
 */
export const UPLOAD_ACCEPTED_UNREADABLE_MESSAGE =
  "El servidor aceptó la subida, pero no se pudo leer su respuesta. Revisa la lista de documentos antes de volver a subir el archivo.";

/**
 * El servidor contestó 2xx (aceptada) pero el cuerpo no se pudo leer. No es un fallo: la subida
 * está aceptada y el archivo llegó. Lo que falta es el identificador del documento, así que se dice
 * eso y se pide mirar la lista, en vez de dar la subida por fallida e invitar a repetirla.
 */
export class UploadAcceptedWithoutDetailsError extends Error {
  constructor(cause?: unknown) {
    super(UPLOAD_ACCEPTED_UNREADABLE_MESSAGE, { cause });
    this.name = "UploadAcceptedWithoutDetailsError";
  }
}

export class UploadUnknownStateError extends Error {
  constructor(cause?: unknown, message: string = UPLOAD_UNKNOWN_STATE_MESSAGE) {
    super(message, { cause });
    this.name = "UploadUnknownStateError";
  }
}

type UploadedDocument = { id: string; task_id: string | null };

function postUpload(
  url: string,
  headers: Record<string, string>,
  body: FormData,
): Promise<Response> {
  return fetch(url, { method: "POST", headers, body });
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
  // Un 5xx no dice si el archivo llegó a guardarse antes de que el servidor fallara. Se trata como
  // el estado incierto de una respuesta perdida: mismo camino, mensaje propio y sin invitar a
  // reintentar, porque repetir puede duplicar un documento que ya está guardado.
  if (response.status >= 500) {
    throw new UploadUnknownStateError(
      new Error(`La subida falló con el código ${response.status}.`),
      uploadUnknownStateAfterServerError(response.status),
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
  const uploadUrl = `${uploadBaseUrl}/projects/${projectId}/documents`;

  let response: Response;
  try {
    response = await postUpload(uploadUrl, headers, formData);
  } catch (error) {
    // Sin código HTTP no se sabe qué pasó en el servidor. No se reintenta (duplicaría el
    // documento si la primera sí se guardó) ni se da por aceptada (podría ser el documento de
    // otra subida con el mismo nombre).
    throw new UploadUnknownStateError(error);
  }

  // Expired Clerk token: refresh once and replay (FormData is re-sendable). No timeout here:
  // uploads can legitimately run long.
  if (response.status === 401 && !hasExplicitCredentials) {
    const outcome = await refreshAuthToken(requestKey);
    if (outcome.kind === "stale") {
      // The user/org changed since this upload was sent: never replay it under another identity.
      throw new AuthContextChangedError();
    }
    if (outcome.kind === "ok") {
      // Same context: re-send ALL original identity headers (X-Tenant-ID included), new token only.
      try {
        response = await postUpload(
          uploadUrl,
          { ...headers, Authorization: `Bearer ${outcome.token}` },
          formData,
        );
      } catch (error) {
        throw new UploadUnknownStateError(error);
      }
      if (response.status === 401 && requestKey !== getAuthContextKey()) {
        throw new AuthContextChangedError();
      }
    }
  }

  if (!response.ok) {
    return throwUploadFailure(response, requestKey, explicitIsCurrentSession);
  }

  try {
    return (await response.json()) as UploadedDocument;
  } catch (error) {
    // 2xx con cuerpo ilegible: aceptada, sin detalles.
    throw new UploadAcceptedWithoutDetailsError(error);
  }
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
