import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { englishInSource, scanPages } from "./spanish-ui-sweep";

const WEB_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");

/** Aciertos de una muestra de código, con un nombre de archivo que no existe. */
function hitsOf(source: string) {
  return englishInSource("muestra.tsx", source);
}

describe("la interfaz de app/(app) está en español", () => {
  it("ninguna página deja textos en inglés conocidos", () => {
    const hits = scanPages(WEB_ROOT);
    const report = hits.map((hit) => `${hit.file}:${hit.line}: [${hit.word}] ${hit.text}`).join("\n");
    expect(report, `Textos en inglés en app/(app):\n${report}`).toBe("");
  });

  it("detecta las cadenas inglesas que ya estaban en las páginas (protege lo traducido en #1549)", () => {
    const before = [
      "<h1>Stakeholders</h1>",
      '<SelectValue placeholder="Select a project" />',
      "<h1>RACI Matrix</h1>",
      "<p>Loading alerts…</p>",
      "<h1>Observability Dashboard</h1>",
      "<h2>Budget Overview</h2>",
      "<DialogTitle>Alert Templates</DialogTitle>",
      "<Button>Matrix View</Button>",
      "<Button>Save Rules</Button>",
      "<Label>Resolution notes</Label>",
      "<Button>Confirm Resolution</Button>",
      "<p>Choose a project to load stakeholders and enable live matrix updates.</p>",
    ];
    for (const source of before) expect(hitsOf(source), source).toHaveLength(1);
  });

  it("no marca español correcto ni los términos que se usan tal cual", () => {
    const clean = [
      "<h1>Interesados</h1>",
      "<p>Elige un proyecto para cargar su matriz de interesados.</p>",
      "<h1>Matriz RACI</h1>",
      "<p>Cargando las alertas…</p>",
      "<p>El score de coherencia está sin evaluar.</p>",
      "<Badge>Vista kanban</Badge>",
      "<p>WBS del proyecto EPC: 3 partidas y 12 alertas.</p>",
      "<p>Proyecto Demo-EPC-01</p>",
      '<SelectValue placeholder="Todos los estados" />',
    ];
    for (const source of clean) expect(hitsOf(source), source).toHaveLength(0);
  });

  it("mira los atributos que se leen en voz alta, no solo el texto visible", () => {
    expect(hitsOf('<button aria-label="Toggle dark mode">x</button>')).toHaveLength(1);
    expect(hitsOf('<input placeholder="Search alerts..." />')).toHaveLength(1);
    expect(hitsOf('<div title="Edit Budget Item"></div>')).toHaveLength(1);
    expect(hitsOf('<img alt="Loading preview" />')).toHaveLength(1);
    expect(hitsOf('<button aria-label="Cerrar el detalle">x</button>')).toHaveLength(0);
  });

  it("no confunde comentarios ni código con copia de interfaz", () => {
    expect(hitsOf("// Loading the report from the API\nconst loading = true;")).toHaveLength(0);
    expect(hitsOf("/** Loading state of the page */\nconst loading = true;")).toHaveLength(0);
    expect(hitsOf("const view = path.join(root, 'app/(app)');")).toHaveLength(0);
  });
});
