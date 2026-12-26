/**
 * Test Suite ID: WEB-00-C2P-04
 * Backlog Task: WEB-00
 */
import type { BeforeSendEvent } from "@vercel/analytics/next";
import { isMarketingPath } from "@/lib/marketing-routes";

const CAMPAIGN_PARAMS: ReadonlySet<string> = new Set([
  "utm_source",
  "utm_medium",
  "utm_campaign",
  "utm_term",
  "utm_content",
]);

/**
 * Lets through public landing views only. From the page URL it keeps the five
 * standard campaign tags, drops any whose value contains "@", and removes the
 * fragment. It does not detect other personal data inside a tag value, and it
 * does not handle the referrer.
 */
export function filterMarketingEvent(
  event: BeforeSendEvent,
): BeforeSendEvent | null {
  if (!URL.canParse(event.url)) return null;

  const url = new URL(event.url);
  if (!isMarketingPath(url.pathname)) return null;

  // Iterate over a copy: deleting while iterating the live list skips entries.
  for (const [key, value] of [...url.searchParams]) {
    if (!CAMPAIGN_PARAMS.has(key) || value.includes("@")) {
      url.searchParams.delete(key);
    }
  }
  url.hash = "";

  return { ...event, url: url.toString() };
}
