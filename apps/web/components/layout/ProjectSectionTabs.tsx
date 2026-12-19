"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { env } from "@/config/env";
import { cn } from "@/lib/utils";
import { projectPathSegment, projectRoute } from "./ProjectTabs";

const timing = [
  { href: "/schedule/changes", label: "¿Qué cambió?" },
  { href: "/schedule/milestones", label: "Hitos y plazos" },
];
const documents = [
  { href: "/documents", label: "Documentos" },
  { href: "/evidence", label: "Evidencia" },
];
const overview = [
  { href: "", label: "Resumen" },
  { href: "/stakeholders", label: "Partes interesadas" },
];

export function ProjectSectionTabs({ projectId }: { projectId: string }) {
  const pathname = usePathname();
  const base = projectRoute(projectId);
  const segment = projectPathSegment(pathname, base);
  const selection = segment === "schedule" || segment === "changes"
    ? { tabs: timing, label: "Plazos y cambios" }
    : segment === "documents" || segment === "evidence"
      ? { tabs: documents, label: "Secciones de documentos" }
      : env.FEATURE_PHASE2_MODULES && (segment === "" || segment === "stakeholders")
        ? { tabs: overview, label: "Secciones del resumen" }
        : null;
  if (!selection) return null;

  return (
    <nav aria-label={selection.label} className="flex flex-wrap gap-x-4 gap-y-1 border-b">
      {selection.tabs.map((tab) => {
        const href = `${base}${tab.href}`;
        const active = pathname === href || (tab.href !== "" && pathname?.startsWith(`${href}/`))
          || (tab.href === "/schedule/changes" && segment === "changes");
        return <Link key={tab.href} href={href} aria-current={active ? "page" : undefined}
          className={cn("inline-flex min-h-11 items-center border-b-2 border-transparent px-2 text-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring", active && "border-primary font-semibold text-foreground")}>
          {tab.label}
        </Link>;
      })}
    </nav>
  );
}
