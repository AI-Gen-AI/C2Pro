/**
 * The documents API answers `status_detail` as English free text (backend copy, not translated there). The
 * screen shows Spanish: known backend sentences are mapped here, the rest keeps the original text. Callers keep
 * branching on the RAW text (the N4 prefixes); only what is displayed goes through this function.
 */
const EXACT: Record<string, string> = {
  "Upload accepted. Ingestion is queued; analysis has not started.":
    "Subida aceptada. La ingesta está en cola; el análisis no ha empezado.",
  "Document parsing is in progress. Analysis has not started.":
    "Se está leyendo el documento. El análisis no ha empezado.",
  "Document parsing and RAG ingestion completed. Analysis must be triggered separately.":
    "Lectura e ingesta del documento completadas. El análisis debe lanzarse por separado.",
  "Document analysis completed.": "Análisis del documento completado.",
  "Document processing failed before analysis could start.":
    "El procesamiento del documento falló antes de empezar el análisis.",
  "Document ingestion is still in progress. Analysis has not started.":
    "La ingesta del documento sigue en curso. El análisis no ha empezado.",
  "Analysis completed and is waiting for a human review decision.":
    "Análisis completado; falta la decisión de una persona revisora.",
  "Automatic analysis did not complete after several attempts. Retry to try again.":
    "El análisis automático no se completó tras varios intentos. Reintenta para probar de nuevo.",
  "A reviewer requested changes. Upload a corrected version to continue.":
    "Un revisor ha pedido cambios. Sube una versión corregida para continuar.",
  "Upload accepted. File stored successfully. Background processing will start when the worker is available.":
    "Subida aceptada y archivo guardado. El procesamiento empezará en cuanto haya capacidad disponible.",
  "Document status reset successfully. Background reprocessing will start when the worker is available.":
    "Estado del documento restablecido. El reprocesamiento empezará en cuanto haya capacidad disponible.",
  "Document reprocessing has been queued.": "El reprocesamiento del documento está en cola.",
  "Document parsing and downstream extraction completed. Analysis orchestration queued.":
    "Lectura y extracción del documento completadas. El análisis está en cola.",
  "WBS source parsed by the deterministic WBS importer. It is never analysed.":
    "Fuente WBS leída por el importador determinista de WBS. Nunca se analiza.",
  "The WBS import has blocking diagnostics. Fix the source and upload a new revision.":
    "La importación WBS tiene errores bloqueantes. Corrige la fuente y sube una nueva versión.",
  "A WBS source document is never ingested or analysed; create a WBS import to parse it deterministically.":
    "Un documento fuente de WBS nunca se ingiere ni se analiza; crea una importación WBS para leerlo de forma determinista.",
};

export function localizeStatusDetail(detail: string | null | undefined): string | null {
  if (typeof detail !== "string") return null;
  const text = detail.trim();
  if (!text) return null;
  if (Object.hasOwn(EXACT, text)) return EXACT[text];
  if (text.startsWith("Partial N4 findings")) {
    return "Hay hallazgos parciales de N4 sin aprobar. Abre los hallazgos propuestos para ver las secciones analizadas, la evidencia y las referencias sin resolver. El reintento automático está desactivado.";
  }
  if (text.startsWith("An earlier N4 execution")) {
    return "Una ejecución anterior de N4 requiere conciliación financiera. Puede haber hallazgos ya guardados. El reintento automático está desactivado para evitar cobros duplicados.";
  }
  if (text.startsWith("AI budget authorization required:")) {
    return "Falta autorizar el presupuesto de IA: no hay un tope de gasto N4 aprobado para este proyecto o documento. El documento se leyó, pero el análisis contractual con IA no se ha ejecutado. Reintentar no servirá hasta configurar el presupuesto.";
  }
  if (text.startsWith("AI budget limit reached.")) {
    return "Límite de presupuesto de IA alcanzado. El análisis contractual con IA está incompleto. Hace falta una decisión autorizada sobre el presupuesto antes de reintentar.";
  }
  const pending = /^(\d+) reviews are pending for this document\. Open the project review queue to act on them\.$/.exec(text);
  if (pending) return `Hay ${pending[1]} revisiones pendientes para este documento. Abre la cola de revisión del proyecto para resolverlas.`;
  const stored = /^WBS source stored\. (.+)$/.exec(text);
  if (stored) return `Fuente WBS guardada. ${localizeStatusDetail(stored[1])}`;
  return text;
}
