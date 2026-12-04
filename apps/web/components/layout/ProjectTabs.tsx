"use client";

import { env } from "@/config/env";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";
import {
  AlertTriangle,
  ClipboardCheck,
  FileText,
  Gauge,
  GitCompareArrows,
  LayoutDashboard,
  ScrollText,
  Settings,
  Users,
  ListTree,
} from "lucide-react";

const tabs = [
  { href: "", label: "Resumen", icon: LayoutDashboard },
  { href: "/coherence", label: "Coherencia", icon: Gauge },
  { href: "/documents", label: "Documentos", icon: FileText },
  { href: "/evidence", label: "Evidencia", icon: Gauge },
  { href: "/changes", label: "¿Qué cambió?", icon: GitCompareArrows },
  { href: "/alerts", label: "Alertas", icon: AlertTriangle },
  { href: "/review", label: "Revisión", icon: ClipboardCheck },
  { href: "/stakeholders", label: "Partes interesadas", icon: Users },
  { href: "/wbs", label: "Desglose (WBS)", icon: ListTree },
  { href: "/analysis", label: "Salud del proyecto", icon: ClipboardCheck },
  { href: "/budget", label: "Presupuesto", icon: Gauge },
  { href: "/report", label: "Informe", icon: ScrollText },
  { href: "/settings", label: "Ajustes", icon: Settings },
];

interface ProjectTabsProps {
  projectId: string;
}

export function ProjectTabs({ projectId }: ProjectTabsProps) {
  const pathname = usePathname() || "";

  return (
    <nav className="mt-3 flex flex-wrap gap-1" aria-label="Pestañas del proyecto">
      {tabs.filter(tab => {
        // The canonical WBS is a shipped, governed surface (ADR-029): always reachable. Only Stakeholders is Phase 2.
        if (tab.href === "/stakeholders") {
          return env.FEATURE_PHASE2_MODULES;
        }
        return true;
      }).map((tab) => {
        const Icon = tab.icon;
        const isActive = tab.href === "" 
          ? pathname === `/projects/${projectId}` || pathname === `/projects/${projectId}/`
          : pathname.endsWith(tab.href) || pathname.includes(`${tab.href}/`);

        return (
          <Link
            key={tab.href}
            href={`/projects/${projectId}${tab.href}`}
            aria-current={isActive ? "page" : undefined}
            className={cn(
              "flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-xs font-medium transition-colors",
              isActive 
                ? "bg-slate-900 text-white border-slate-900" 
                : "text-muted-foreground hover:border-primary/30 hover:bg-accent hover:text-foreground"
            )}
          >
            <Icon className="h-3.5 w-3.5" strokeWidth={1.5} />
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}
