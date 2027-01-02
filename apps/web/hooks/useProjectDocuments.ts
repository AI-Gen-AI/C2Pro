/**
 * useProjectDocuments Hook
 * Fetches and manages project documents from the backend
 */

import { useQuery } from '@tanstack/react-query';
import { getProjectDocuments } from '@/lib/api';
import type { DocumentListResponse } from '@/types/backend';
import type { DocumentInfo } from '@/types/document';
import { isDocumentProcessingInFlight } from '@/lib/documents/processing-state';

interface UseProjectDocumentsResult {
  documents: DocumentInfo[];
  /** Si ya se ha leído la lista alguna vez: una lista vacía leída no es un fallo. */
  hasData: boolean;
  loading: boolean;
  error: Error | null;
  refetch: () => Promise<void>;
}

/**
 * Map backend DocumentType to frontend type
 */
const documentTypeMap: Record<string, DocumentInfo['type']> = {
  contract: 'contract',
  schedule: 'schedule',
  budget: 'budget',
  specification: 'specification',
  technical_spec: 'technical_spec',
  drawing: 'drawing',
  other: 'other',
};

/**
 * Transform backend DocumentResponse to frontend DocumentInfo
 */
function transformDocument(doc: DocumentListResponse): DocumentInfo {
  // Map file format to extension based on filename
  const extension = doc.filename?.split('.').pop()?.toLowerCase() || 'pdf';
  const validExtension = ['pdf', 'xlsx', 'docx', 'bc3', 'dwg', 'csv'].includes(extension)
    ? extension as DocumentInfo['extension']
    : 'pdf';

  // Map document type (if provided in response, otherwise default)
  const backendType = doc.document_type?.toLowerCase();
  const mappedType = backendType ? documentTypeMap[backendType] || 'other' : 'other';

  return {
    id: doc.id,
    name: doc.filename || 'Untitled',
    type: mappedType,
    extension: validExtension,
    url: '',
    totalPages: undefined,
    fileSize: doc.file_size_bytes || 0,
    uploadedAt: doc.uploaded_at ? new Date(doc.uploaded_at) : undefined,
    status: doc.status,
    lifecycleStatus: doc.lifecycle_status,
    statusDetail: doc.status_detail,
    processingFailure: doc.processing_failure,
    retryInProgress: doc.retry_in_progress,
    retryable: doc.retryable,
    reviewCount: doc.review_count ?? undefined,
    reviewItemId: doc.review_item_id ?? undefined,
  };
}

/**
 * Hook to fetch documents for a specific project
 */
export function useProjectDocuments(projectId: string | null): UseProjectDocumentsResult {
  const documentsQuery = useQuery({
    queryKey: ['project-documents', projectId],
    enabled: Boolean(projectId),
    queryFn: async () => {
      if (!projectId) {
        return [];
      }

      const fetchedDocs = await getProjectDocuments(projectId);
      return fetchedDocs.map(transformDocument);
    },
    refetchInterval: (query) =>
      query.state.data?.some(isDocumentProcessingInFlight) ? 5000 : false,
  });

  const error =
    documentsQuery.error instanceof Error
      ? documentsQuery.error
      : documentsQuery.error
        ? new Error('Failed to fetch documents')
        : null;

  return {
    documents: documentsQuery.data ?? [],
    hasData: documentsQuery.data !== undefined,
    loading: documentsQuery.isLoading,
    error,
    // `throwOnError` es lo que hace que un fallo del GET llegue a quien espera el refresco:
    // TanStack Query resuelve por defecto aunque la consulta falle, y entonces el llamante no
    // puede distinguir «lista actualizada» de «no se pudo leer la lista».
    refetch: async () => {
      await documentsQuery.refetch({ throwOnError: true });
    },
  };
}
