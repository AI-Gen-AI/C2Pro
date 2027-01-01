/**
 * Test Suite ID: S3-03
 * Roadmap Reference: S3-03 Dynamic watermark (pseudonymized ID)
 */
"use client";

import { sanitizeWatermarkPayload, type WatermarkPayloadInput } from "@/components/features/evidence/watermark-sanitize";

interface EvidenceWatermarkOverlayProps {
  watermark: WatermarkPayloadInput;
}

export function EvidenceWatermarkOverlay({ watermark }: EvidenceWatermarkOverlayProps) {
  const safe = sanitizeWatermarkPayload(watermark);
  // Pseudonymized id + timestamp only (leak tracing). The deployment
  // environment name and free-form notes are internal metadata and are never
  // rendered.
  const display = [safe.pseudonymId, safe.timestampIso].filter(Boolean).join(" • ");

  const tiles = Array.from({ length: 6 }, (_, index) => (
    <span
      key={`wm-${index}`}
      data-testid="evidence-watermark-tile"
      aria-hidden="true"
      className="max-w-full truncate whitespace-nowrap px-4 py-6 font-mono text-xs"
    >
      {display}
    </span>
  ));

  return (
    <div
      data-testid="evidence-watermark-overlay"
      data-watermark-style="tilted-grid"
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 z-10 grid select-none grid-cols-2 content-around justify-items-center overflow-hidden text-muted-foreground opacity-25 [&>span]:-rotate-[20deg]"
    >
      {tiles}
    </div>
  );
}
