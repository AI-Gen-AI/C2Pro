/**
 * Test Suite ID: WEB-00-C2P-01
 * Backlog Task: WEB-00
 *
 * Public landing routes whose HTML must be served without waiting for Clerk.
 * Never list a route that reads tenant data or calls the authenticated API.
 */
const MARKETING_PATHS: ReadonlySet<string> = new Set(["/", "/en"]);

export function isMarketingPath(pathname: string | null): boolean {
  return pathname !== null && MARKETING_PATHS.has(pathname);
}
