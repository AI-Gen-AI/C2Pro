import type { PilotDocumentOption } from "@/lib/pilot-review/use-pilot-findings";

/**
 * Several documents have an analysis (B1 `selective_reviews`, one entry per document): the report opens on the latest
 * selective run and the buyer can switch to another document here.
 */
export function DocumentSelector({
  documents,
  value,
  onChange,
  required,
}: Readonly<{
  documents: readonly PilotDocumentOption[];
  value: string | null;
  onChange: (documentId: string | null) => void;
  required: boolean;
}>) {
  if (documents.length < 2) return null;
  return (
    <div className="space-y-2 rounded-lg border bg-card p-3" data-testid="document-selector">
      <label className="text-sm font-medium" htmlFor="pilot-document-select">Documento de la revisión</label>
      <select
        id="pilot-document-select"
        className="block w-full rounded-md border bg-background px-3 py-2 text-sm"
        value={value ?? ""}
        onChange={(event) => onChange(event.target.value || null)}
      >
        <option value="">Elige un documento…</option>
        {documents.map((doc, index) => (
          <option key={doc.documentId} value={doc.documentId}>
            {doc.name ?? `Documento ${index + 1}`}
          </option>
        ))}
      </select>
      {required ? (
        <p className="text-sm text-muted-foreground" role="status" data-testid="document-choice-required">
          Este proyecto tiene varios documentos analizados. Elige uno para ver su revisión.
        </p>
      ) : null}
    </div>
  );
}
