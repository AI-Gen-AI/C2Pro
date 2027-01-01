/**
 * Rutas públicas de marketing: la portada en sus dos idiomas. Su HTML no puede
 * depender de Clerk ni cargar su cliente: son la primera impresión y el peso de
 * la página se nota.
 *
 * Nunca metas aquí una ruta que lea datos del inquilino o llame a la API
 * autenticada.
 */
const MARKETING_PATHS: ReadonlySet<string> = new Set(["/", "/en"]);

export function isMarketingPath(pathname: string | null): boolean {
  return pathname !== null && MARKETING_PATHS.has(pathname);
}
