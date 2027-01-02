"use client";

/**
 * Marca de proyecto sintético (ADR-038, enmienda 2027-01-01).
 *
 * Un proyecto marcado como de prueba con datos sintéticos no necesita autorización de cliente para
 * analizar con IA. La marca la pone operación y queda auditada; la pantalla solo la muestra. Se lee
 * del mismo endpoint que la pantalla de consentimiento para que el proyecto se vea como lo que es
 * en cualquier página.
 */

import { useQuery } from "@tanstack/react-query";
import { apiClient } from "@/lib/api/client";

export type ProjectSyntheticMark = {
  synthetic_declared?: boolean;
  synthetic_declared_at?: string | null;
};

export const useProjectSyntheticMark = (projectId?: string | null) =>
  useQuery({
    queryKey: ["project-synthetic-mark", projectId],
    queryFn: async () => {
      const response = await apiClient.get<ProjectSyntheticMark>(
        `/projects/${projectId}/document-ai-authorization`
      );
      return response.data;
    },
    enabled: Boolean(projectId),
    staleTime: 60_000,
    retry: false,
  });
