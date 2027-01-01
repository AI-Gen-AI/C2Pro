/**
 * Clerk Proxy for Route Protection
 *
 * Next.js 16 renamed middleware to proxy and runs it on the Node.js runtime.
 * Public routes are accessible without authentication.
 * Protected routes redirect to /sign-in.
 *
 * @see https://clerk.com/docs/reference/nextjs/clerk-middleware
 * @see https://nextjs.org/docs/app/api-reference/file-conventions/proxy
 */

import { clerkMiddleware, createRouteMatcher } from "@clerk/nextjs/server";
import { PROXY_MATCHER } from "@/lib/proxy-matcher";

/**
 * Public routes that don't require authentication
 */
const isPublicRoute = createRouteMatcher([
  "/",
  "/en",
  "/pricing",
  "/about",
  "/contact",
  "/sign-in(.*)",
  "/sign-up(.*)",
  "/login",
  "/register",
  "/api/webhooks/clerk(.*)",
  "/api/health",
  "/api/waitlist",
  "/demo(.*)",
]);

export default clerkMiddleware(async (auth, req) => {
  if (isPublicRoute(req)) {
    return;
  }

  await auth.protect();
});

export const config = {
  matcher: [PROXY_MATCHER],
};
