"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import type { WBSProposalPreviewResponse } from "@/lib/api/generated/models";
import {
  createWbsFromDeterministicProposalApiV1ProjectsProjectIdWbsProposalsCandidatesPost as createDraft,
  previewInitialWbsApiV1ProjectsProjectIdWbsProposalsPreviewPost as previewWbs,
} from "@/lib/api/generated/wbs-proposals/wbs-proposals";

const messages: Record<string, string> = {
  WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED: "Hace falta un cronograma base y un presupuesto contratado aprobados para este proyecto.",
  WBS_PROPOSAL_AMBIGUOUS_SOURCE: "Hay más de una fuente aprobada para el mismo uso. Resuelve cuál está vigente antes de continuar.",
  WBS_PROPOSAL_BASELINE_EXISTS: "Este proyecto ya tiene una WBS aprobada. Usa un cambio a la línea base en lugar de una propuesta inicial.",
  WBS_PROPOSAL_NODE_LIMIT: "Las fuentes superan el límite de nodos de esta propuesta. No se ha recortado ni guardado nada.",
  WBS_PROPOSAL_SOURCE_SCOPE_UNAVAILABLE: "Una fila aprobada no identifica un alcance utilizable. No se ha guardado ningún borrador.",
  WBS_PROPOSAL_STALE: "La propuesta ha cambiado. Vuelve a generarla y revísala antes de crear el borrador.",
};

type Props = {
  projectId: string;
  disabled?: boolean;
  onDraftCreated: (id: string) => void;
};

function messageFor(error: unknown) {
  const code = (error as { response?: { data?: { error_code?: string } } } | null)
    ?.response?.data?.error_code;
  return { text: (code && messages[code]) || "No se pudo completar la operación. Vuelve a intentarlo.", stale: code === "WBS_PROPOSAL_STALE" };
}

export function WBSProposalEntry({ projectId, disabled, onDraftCreated }: Props) {
  const [profile, setProfile] = useState<"" | "epc" | "software">("");
  const [pending, setPending] = useState(false);
  const [preview, setPreview] = useState<WBSProposalPreviewResponse | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const active = useRef(true);
  const requestPending = useRef(false);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  async function run(operation: () => Promise<void>) {
    if (requestPending.current || disabled) return;
    requestPending.current = true;
    setPending(true);
    setMessage(null);
    try {
      await operation();
    } catch (error) {
      if (!active.current) return;
      const result = messageFor(error);
      setMessage(result.text);
      if (result.stale) setPreview(null);
    } finally {
      requestPending.current = false;
      if (active.current) setPending(false);
    }
  }

  function generate() {
    if (!profile) return;
    setPreview(null);
    void run(async () => {
      const result = await previewWbs(projectId, { profile, provider: "deterministic" });
      if (active.current) setPreview(result);
    });
  }

  function continueToDraft() {
    if (!preview) return;
    void run(async () => {
      const result = await createDraft(projectId, {
        profile: preview.proposal.profile,
        expected_digest: preview.digest,
        title: `Propuesta inicial · ${profile === "epc" ? "EPC" : "Software"}`,
      });
      if (!active.current) return;
      setPreview(null);
      onDraftCreated(result.change_set_id);
    });
  }

  return (
    <section className="space-y-3 rounded border p-3" aria-labelledby="wbs-proposal-heading">
      <h3 className="font-medium" id="wbs-proposal-heading">Proponer WBS desde fuentes aprobadas</h3>
      <p className="text-sm text-muted-foreground">
        La propuesta determinista usa el cronograma y el presupuesto aprobados. Generarla no crea un borrador ni cambia la WBS aprobada.
      </p>
      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1">
          <Label htmlFor="wbs-proposal-profile">Tipo de proyecto</Label>
          <select id="wbs-proposal-profile" className="block rounded border bg-background px-3 py-2 text-sm" value={profile}
            disabled={disabled || pending} onChange={(event) => {
              setProfile(event.target.value === "software" ? "software" : event.target.value === "epc" ? "epc" : "");
              setPreview(null);
              setMessage(null);
            }}>
            <option value="">Selecciona un tipo</option>
            <option value="epc">EPC</option>
            <option value="software">Software</option>
          </select>
        </div>
        <Button type="button" variant="outline" onClick={generate} disabled={disabled || pending || !profile}>Generar propuesta</Button>
      </div>
      {pending ? <p role="status" className="text-sm">Procesando…</p> : null}
      {message ? <p role="alert" className="text-sm text-destructive">{message}</p> : null}
      {preview ? (
        <div className="space-y-3">
          <ul aria-label="Nodos propuestos" className="max-h-96 space-y-2 overflow-y-auto pr-2">
            {preview.proposal.nodes.map((node) => (
              <li key={node.ref} className={`rounded border p-2 text-sm ${node.parent_ref ? "ml-5" : ""}`}>
                <p className="break-words font-medium">{node.name}</p>
                <p className="text-muted-foreground">{node.rationale}</p>
                <ul className="break-words text-muted-foreground">
                  {node.origins.map((origin) => (
                    <li key={`${origin.revision_id}:${origin.locator}`}>
                      {origin.family === "budget" ? "Presupuesto aprobado" : "Cronograma aprobado"}: {origin.locator}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap gap-2">
            <Button type="button" onClick={continueToDraft} disabled={disabled || pending}>Crear borrador para editar</Button>
            <Button type="button" variant="ghost" onClick={() => setPreview(null)} disabled={disabled || pending}>Descartar propuesta</Button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
