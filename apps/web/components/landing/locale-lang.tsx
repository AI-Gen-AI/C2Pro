"use client";

import { useEffect } from "react";

/**
 * El layout raíz no conoce el idioma de la ruta, así que declara `es` (el
 * idioma por defecto del producto) y este componente alinea `document.lang`
 * cuando la página es la inglesa. Sin él, `/en` viajaría como `lang="es"`.
 */
export function LocaleLang({ locale }: { locale: string }) {
  useEffect(() => {
    const root = document.documentElement;
    const previous = root.lang;
    root.lang = locale;
    // Al salir de la página que declaraba otro idioma, el documento vuelve al que tenía: el layout
    // raíz sirve `es` y no debe heredar `en` cuando se navega a una ruta que no es la inglesa.
    return () => {
      root.lang = previous || "es";
    };
  }, [locale]);

  return null;
}
