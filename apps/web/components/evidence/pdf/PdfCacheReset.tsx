"use client";

import { useEffect } from "react";
import { clearPdfCache } from "./AuthenticatedPdfSource";

/** Mounted once per project: leaving the project (or switching to another) revokes the cached PDF bytes. */
export function PdfCacheReset({ projectId }: Readonly<{ projectId: string }>) {
  useEffect(() => () => clearPdfCache(), [projectId]);
  return null;
}
