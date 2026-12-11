import type { ReactNode } from "react";
import { PdfCacheReset } from "@/components/evidence/pdf/PdfCacheReset";
import { ProjectHeaderCard } from "@/components/layout/ProjectHeaderCard";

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
      <PdfCacheReset projectId={id} />
      {children}
    </section>
  );
}
