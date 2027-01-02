/**
 * Test Suite ID: TASK-1467
 * Coverage: project shell header resolves project display names from the backend
 */
'use client';

import { useProject } from "@/hooks/useProject";
import { useProjectSyntheticMark } from "@/hooks/useProjectSyntheticMark";
import { Badge } from "@/components/ui/badge";

interface ProjectHeaderCardProps {
  projectId: string;
}

export function ProjectHeaderCard({ projectId }: ProjectHeaderCardProps) {
  const { data } = useProject(projectId);
  const { data: syntheticMark } = useProjectSyntheticMark(projectId);
  const projectName = data?.name?.trim() || projectId;
  // Un proyecto de prueba con datos sintéticos se ve como tal en todas sus páginas: no pide
  // autorización de cliente para analizar con IA (ADR-038).
  const isSynthetic = syntheticMark?.synthetic_declared === true;

  return (
    <div className="rounded-md border bg-card p-4">
      <div className="text-[10px] font-medium uppercase tracking-widest text-muted-foreground">
        Proyecto
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-lg font-semibold">{projectName}</h2>
        {isSynthetic ? (
          <Badge variant="outline" data-testid="project-synthetic-badge">
            Proyecto sintético
          </Badge>
        ) : null}
      </div>
    </div>
  );
}
