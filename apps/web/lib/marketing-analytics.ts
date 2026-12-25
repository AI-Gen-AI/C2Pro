/**
 * Test Suite ID: WEB-00-C2P-04
 * Backlog Task: WEB-00
 */
import type { BeforeSendEvent } from "@vercel/analytics/next";
import { isMarketingPath } from "@/lib/marketing-routes";

/**
 * Lets through public landing views only, and strips every query parameter
 * except campaign tags so personal data in a URL never reaches analytics.
 */
export function filterMarketingEvent(
  event: BeforeSendEvent,
): BeforeSendEvent | null {
  if (!URL.canParse(event.url)) return null;

  const url = new URL(event.url);
  if (!isMarketingPath(url.pathname)) return null;

  for (const key of [...url.searchParams.keys()]) {
    if (!key.startsWith("utm_")) url.searchParams.delete(key);
  }
  url.hash = "";

  return { ...event, url: url.toString() };
}
