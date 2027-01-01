/**
 * Rutas que el proxy de Clerk no debe interceptar.
 *
 * Next 16 ejecuta el proxy en el runtime de Node. Todo lo que caiga dentro de
 * este matcher pasa por `clerkMiddleware`; lo que quede fuera se sirve tal cual.
 * Los ficheros de rastreo (`robots.txt`, `sitemap.xml`) y la imagen Open Graph
 * tienen que quedar fuera: si el proxy los intercepta, un visitante anónimo
 * recibe una redirección a /sign-in y Google no puede leerlos.
 *
 * `lib/proxy-matcher.ts` vive aparte de `proxy.ts` para poder probar el matcher
 * sin cargar Clerk.
 */
export const PROXY_MATCHER =
  "/((?!$|_next|_vercel(?:/|$)|robots\\.txt$|sitemap\\.xml$|opengraph-image$|demo(?:/|$)|sign-in(?:/|$)|sign-up(?:/|$)|login(?:/|$)|register(?:/|$)|pricing(?:/|$)|about(?:/|$)|contact(?:/|$)|api/health(?:/|$)|api/webhooks/clerk(?:/|$)|[^?]*\\.(?:html?|css|js(?!on)|jpe?g|webp|gif|svg|ttf|woff2?|ico|csv|docx?|xlsx?|zip|webmanifest)).*)";

/** True cuando el proxy NO intercepta la ruta (se sirve directamente). */
export function isExcludedFromProxy(pathname: string): boolean {
  return !new RegExp(`^${PROXY_MATCHER}$`).test(pathname);
}
