import { ProjectProcurementPlan } from "@/components/features/procurement/ProjectProcurementPlan";

export default async function ProcurementPlanPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <ProjectProcurementPlan projectId={id} />;
}
