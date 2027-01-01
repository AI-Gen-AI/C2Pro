import type { Metadata } from "next";
import type { ReactNode } from "react";

/**
 * El acceso y el registro no son contenido público: no se indexan. El título
 * de la portada ("C2Pro · Inteligencia documental…") tampoco debe heredarse
 * en estas pantallas.
 */
export const metadata: Metadata = {
  robots: { index: false, follow: false },
};

export default function AuthLayout({ children }: { children: ReactNode }) {
  return children;
}
