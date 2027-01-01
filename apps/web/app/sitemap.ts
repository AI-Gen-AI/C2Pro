/**
 * Test Suite ID: TASK-FRT-202
 * Backlog Task: TASK-FRT-202
 */
import type { MetadataRoute } from "next";

const baseUrl = "https://www.c2pro.io";

// Fecha de compilación: el sitemap no puede anunciar un `lastModified` de julio
// mientras la portada cambia cada semana.
const lastModified = new Date();

const languages = {
  es: `${baseUrl}/`,
  en: `${baseUrl}/en`,
  "x-default": `${baseUrl}/`,
};

export default function sitemap(): MetadataRoute.Sitemap {
  return [
    {
      url: `${baseUrl}/`,
      lastModified,
      priority: 1,
      alternates: {
        languages,
      },
    },
    {
      url: `${baseUrl}/en`,
      lastModified,
      priority: 0.9,
      alternates: {
        languages,
      },
    },
  ];
}
