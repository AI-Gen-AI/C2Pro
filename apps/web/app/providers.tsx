"use client";
import { QueryClientProvider } from "@tanstack/react-query";
import { usePathname } from "next/navigation";
import { ThemeProvider } from "next-themes";
import type { ReactNode } from "react";
import { useEffect, useState } from "react";
import { ClerkShell } from "@/components/providers/ClerkShell";
import { createQueryClient } from "@/lib/api/queryClient";
import "@/lib/api/config";
import { SentryInit } from "@/components/providers/SentryInit";
import { isMarketingPath } from "@/lib/marketing-routes";
import {
  useAppModeStore,
  isExplicitDemoRoute,
} from "@/stores/app-mode";

interface ProvidersProps {
  children: ReactNode;
}

export function Providers({ children }: ProvidersProps) {
  const pathname = usePathname();
  const syncWithPathname = useAppModeStore((state) => state.syncWithPathname);
  const demoEnvironmentEnabled = useAppModeStore(
    (state) => state.demoEnvironmentEnabled,
  );
  const [client] = useState(() => createQueryClient());
  const shouldUseDemoMode =
    demoEnvironmentEnabled && isExplicitDemoRoute(pathname);
  const [mswReady, setMswReady] = useState(!shouldUseDemoMode);

  useEffect(() => {
    syncWithPathname(pathname);
  }, [pathname, syncWithPathname]);

  useEffect(() => {
    if (!shouldUseDemoMode) {
      setMswReady(true);
      return;
    }

    async function initMsw() {
      const { worker } = await import("@/mocks/browser");
      await worker.start({ onUnhandledRequest: "bypass", quiet: true });
      setMswReady(true);
    }

    initMsw();
  }, [shouldUseDemoMode]);

  if (!mswReady) {
    return (
      <div className="flex h-screen items-center justify-center">
        <span className="text-sm text-muted-foreground">
          Initializing demo environment...
        </span>
      </div>
    );
  }

  return (
    <>
      <SentryInit />
      {/* QueryClient por fuera de ClerkShell: AuthSync y el modo demo usan
          react-query y no pueden quedar sin cliente. */}
      <QueryClientProvider client={client}>
        <ThemeProvider attribute="class" defaultTheme="light" enableSystem>
          {isMarketingPath(pathname) ? (
            children
          ) : (
            <ClerkShell>{children}</ClerkShell>
          )}
        </ThemeProvider>
      </QueryClientProvider>
    </>
  );
}
