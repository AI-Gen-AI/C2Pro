"use client";

import { ClerkProvider } from "@clerk/nextjs";
import type { ReactNode } from "react";
import { AuthSync } from "@/components/providers/AuthSync";
import { AuthProvider } from "@/contexts/AuthContext";
import { DemoModeProvider } from "@/contexts/demo-mode";

/**
 * Todo lo que necesita Clerk: la sesión, el inquilino y el modo demo. Se monta
 * en todas las rutas menos las de marketing (ver lib/marketing-routes.ts), que
 * se sirven sin Clerk.
 */
export function ClerkShell({ children }: { children: ReactNode }) {
  return (
    <ClerkProvider>
      <AuthSync>
        <AuthProvider>
          <DemoModeProvider>{children}</DemoModeProvider>
        </AuthProvider>
      </AuthSync>
    </ClerkProvider>
  );
}
