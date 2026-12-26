"use client";

/**
 * Test Suite ID: WEB-00-C2P-04
 * Backlog Task: WEB-00
 *
 * Not mounted in the first delivery: activation waits for a decision on the
 * data sent in campaign tags and in the referrer.
 */
import { Analytics } from "@vercel/analytics/next";
import { usePathname } from "next/navigation";
import { filterMarketingEvent } from "@/lib/marketing-analytics";
import { isMarketingPath } from "@/lib/marketing-routes";

export function SiteAnalytics() {
  if (!isMarketingPath(usePathname())) return null;

  return <Analytics beforeSend={filterMarketingEvent} />;
}
