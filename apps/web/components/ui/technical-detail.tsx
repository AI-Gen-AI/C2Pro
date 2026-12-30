"use client";

import { useOrganization } from "@clerk/nextjs";
import { technicalText } from "@/lib/ui/user-messages";

function useIsAdmin(): boolean {
  try {
    const { membership, isLoaded } = useOrganization();
    return Boolean(isLoaded && membership?.role === "org:admin");
  } catch {
    // No organisation context available (for example outside the authenticated shell): no technical detail.
    return false;
  }
}

/** The raw error text, collapsed and visible to organisation administrators only. Nothing for other users. */
export function TechnicalDetail({ error }: Readonly<{ error: unknown }>) {
  const isAdmin = useIsAdmin();
  const text = technicalText(error);
  if (!isAdmin || !text) return null;
  return (
    <details className="mt-1 text-xs text-muted-foreground" data-testid="technical-detail">
      <summary className="cursor-pointer">Detalle técnico</summary>
      <pre className="mt-1 whitespace-pre-wrap break-words">{text}</pre>
    </details>
  );
}
