import type { Metadata } from "next";
import type { ReactNode } from "react";
import { DemoBanner } from "@/components/layout/DemoBanner";

// La demo pública enseña datos de ejemplo: no debe indexarse ni competir en
// resultados con las páginas de producto.
export const metadata: Metadata = {
  robots: { index: false, follow: false },
};

export default function DemoLayout({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen bg-background">
      <DemoBanner />
      <div
        className="border-b border-warning/20 bg-warning-bg/40 px-6 py-3"
        aria-label="Contexto de la demostración"
      >
        <p className="text-xs font-semibold uppercase tracking-[0.2em] text-warning">
          Recorrido de demostración
        </p>
        <p className="mt-1 text-sm text-warning">
          Esta zona se apoya en registros de ejemplo bajo <code>/demo</code> y
          está separada del espacio de trabajo real con sesión.
        </p>
      </div>
      <main className="p-6">{children}</main>
    </div>
  );
}
