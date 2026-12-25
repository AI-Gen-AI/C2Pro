/** Test Suite ID: JV1-DEADLINE-ALERTS-API */
"use client";

import { useParams } from "next/navigation";
import { ProjectDeadlines } from "@/components/features/alerts/ProjectDeadlines";

export default function ProjectMilestonesPage() {
  const { id } = useParams<{ id: string }>();
  return (
    <section className="space-y-4" aria-labelledby="milestones-title">
      <h1 id="milestones-title" className="text-3xl font-bold tracking-tight">
        Hitos y plazos
      </h1>
      <ProjectDeadlines projectId={id} mode="milestones" />
    </section>
  );
}
