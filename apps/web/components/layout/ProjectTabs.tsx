"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useId, useState } from "react";
import {
  Activity, AlertTriangle, CalendarClock, ChevronDown, ClipboardCheck,
  FileText, Gauge, LayoutDashboard, ListTree, Package, ScrollText, Settings, Wallet,
} from "lucide-react";
import { cn } from "@/lib/utils";

const sections = [
  { segment: "", label: "Resumen", icon: LayoutDashboard },
  { segment: "alerts", label: "Alertas", icon: AlertTriangle },
  { segment: "review", label: "Revisión", icon: ClipboardCheck },
  { segment: "coherence", label: "Coherencia", icon: Gauge },
  { segment: "analysis", label: "Salud", icon: Activity },
  { segment: "budget", label: "Presupuesto", icon: Wallet },
  { segment: "schedule", href: "/schedule/changes", label: "Plazos y cambios", icon: CalendarClock },
  { segment: "wbs", label: "WBS", icon: ListTree },
  { segment: "procurement-plan", label: "Compras", icon: Package },
  { segment: "documents", label: "Documentos", icon: FileText },
  { segment: "report", label: "Informes", icon: ScrollText },
] as const;

export function projectRoute(projectId: string) {
  return `/projects/${encodeURIComponent(projectId)}`;
}

export function projectPathSegment(pathname: string | null, base: string) {
  if (pathname === base || pathname === `${base}/`) return "";
  return pathname?.startsWith(`${base}/`) ? pathname.slice(base.length + 1).split("/")[0] : undefined;
}

function activeSection(segment: string | undefined) {
  if (segment === "changes") return "schedule";
  if (segment === "evidence") return "documents";
  if (segment === "stakeholders") return "";
  return segment;
}

export function ProjectTabs({ projectId }: { projectId: string }) {
  const pathname = usePathname();
  return <ProjectNavigation key={pathname} projectId={projectId} pathname={pathname} />;
}

function ProjectNavigation({ projectId, pathname }: { projectId: string; pathname: string | null }) {
  const navId = useId();
  const [isOpen, setIsOpen] = useState(false);
  const base = projectRoute(projectId);
  const active = activeSection(projectPathSegment(pathname, base));
  const label = sections.find((section) => section.segment === active)?.label ?? (active === "settings" ? "Ajustes" : "Proyecto");
  const close = () => setIsOpen(false);

  return (
    <aside className="rounded-lg border bg-card p-2 xl:sticky xl:top-2" aria-label="Menú del proyecto">
      <div className="flex items-center justify-between gap-1">
        <button
          type="button"
          aria-controls={navId}
          aria-expanded={isOpen}
          className="inline-flex min-h-11 flex-1 items-center justify-between gap-2 rounded-md px-2 text-left text-sm font-medium hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring xl:hidden"
          onClick={() => setIsOpen((open) => !open)}
        >
          <span>Menú del proyecto <span className="ml-1 text-muted-foreground">· {label}</span></span>
          <ChevronDown aria-hidden="true" className={cn("size-4 shrink-0 transition-transform", isOpen && "rotate-180")} />
        </button>
        <span className="hidden px-2 text-xs font-medium text-muted-foreground xl:block">Menú del proyecto</span>
        <Link
          href={`${base}/settings`}
          aria-label="Ajustes"
          aria-current={active === "settings" ? "page" : undefined}
          title="Ajustes"
          onClick={close}
          className={cn("inline-flex size-11 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring", active === "settings" && "bg-accent text-foreground")}
        >
          <Settings aria-hidden="true" className="size-4" />
        </Link>
      </div>
      <nav id={navId} aria-label="Pestañas del proyecto" className={cn("mt-1 xl:block", !isOpen && "hidden")}>
        <ul className="space-y-1">
          {sections.map((section) => {
            const Icon = section.icon;
            const isActive = section.segment === active;
            const href = "href" in section ? section.href : section.segment ? `/${section.segment}` : "";
            return <li key={section.segment}>
              <Link
                href={`${base}${href}`}
                aria-current={isActive ? "page" : undefined}
                onClick={close}
                className={cn("flex min-h-11 items-center gap-2 rounded-md border border-transparent px-2 py-2 text-sm text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring xl:min-h-9", isActive && "border-border bg-accent font-semibold text-foreground")}
              >
                <Icon aria-hidden="true" className="size-4 shrink-0" strokeWidth={1.7} />
                {section.label}
              </Link>
            </li>;
          })}
        </ul>
      </nav>
    </aside>
  );
}
