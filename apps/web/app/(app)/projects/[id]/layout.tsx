import type { ReactNode } from "react";
import { PdfCacheReset } from "@/components/evidence/pdf/PdfCacheReset";
import { BuyerFirstSession } from "@/components/features/onboarding/BuyerFirstSession";
import { ProjectHeaderCard } from "@/components/layout/ProjectHeaderCard";
import { ProjectTabs } from "@/components/layout/ProjectTabs";
import { ProjectSectionTabs } from "@/components/layout/ProjectSectionTabs";

export default async function ProjectLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;

  return (
    <section className="space-y-5">
      <ProjectHeaderCard projectId={id} />
      <BuyerFirstSession projectId={id} />
      <PdfCacheReset projectId={id} />
      <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[12rem_minmax(0,1fr)] xl:gap-6">
        <ProjectTabs key={id} projectId={id} />
        <div className="min-w-0 space-y-4">
          <ProjectSectionTabs projectId={id} />
          {children}
        </div>
      </div>
    </section>
  );
}
