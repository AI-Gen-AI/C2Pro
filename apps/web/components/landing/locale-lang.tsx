"use client";

import { useEffect } from "react";

/**
 * El layout raíz no conoce el idioma de la ruta, así que declara `es` (el
 * idioma por defecto del producto) y este componente alinea `document.lang`
 * cuando la página es la inglesa. Sin él, `/en` viajaría como `lang="es"`.
 */
export function LocaleLang({ locale }: { locale: string }) {
  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  return null;
}
