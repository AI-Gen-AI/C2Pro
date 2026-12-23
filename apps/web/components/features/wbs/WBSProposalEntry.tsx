"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { LONG_REQUEST_TIMEOUT_MS, orvalApiClient } from "@/lib/api/client";
import type { WBSModelNodeDecision, WBSProposalPreviewResponse } from "@/lib/api/generated/models";
import {
  createWbsFromDeterministicProposalApiV1ProjectsProjectIdWbsProposalsCandidatesPost as createDraft,
  createWbsFromModelProposalApiV1ProjectsProjectIdWbsProposalsModelCandidatesPost as createModelDraft,
  previewInitialWbsApiV1ProjectsProjectIdWbsProposalsPreviewPost as previewWbs,
  wbsProposalProvidersApiV1ProjectsProjectIdWbsProposalsProvidersGet as listProviders,
} from "@/lib/api/generated/wbs-proposals/wbs-proposals";

const messages: Record<string, string> = {
  WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED: "Hace falta un cronograma base y un presupuesto contratado aprobados para este proyecto.",
  WBS_PROPOSAL_AMBIGUOUS_SOURCE: "Hay más de una fuente aprobada para el mismo uso. Resuelve cuál está vigente antes de continuar.",
  WBS_PROPOSAL_BASELINE_EXISTS: "Este proyecto ya tiene una WBS aprobada. Usa un cambio a la línea base en lugar de una propuesta inicial.",
  WBS_PROPOSAL_NODE_LIMIT: "Las fuentes superan el límite de nodos de esta propuesta. No se ha recortado ni guardado nada.",
  WBS_PROPOSAL_SOURCE_SCOPE_UNAVAILABLE: "Una fila aprobada no identifica un alcance utilizable. No se ha guardado ningún borrador.",
  WBS_PROPOSAL_DISCARDED_PARENT: "Para incluir un nodo, acepta o edita también su nodo padre.",
  WBS_PROPOSAL_INVALID_WORK_PACKAGE: "Un grupo sin paquetes no es ejecutable. Descarta también el grupo o conserva al menos un paquete.",
  WBS_PROPOSAL_BUDGET_UNAVAILABLE: "No hay presupuesto disponible para esta propuesta con IA.",
  WBS_PROPOSAL_MODEL_ROW_LIMIT: "La vista preliminar de IA no admite tantas filas. Puedes usar la vía determinista.",
  WBS_PROPOSAL_MODEL_UNAVAILABLE: "El modelo o la anonimización no están disponibles. Puedes usar la vía determinista.",
  WBS_PROPOSAL_MODEL_REQUEST_UNAVAILABLE: "La solicitud anterior aún no tiene una propuesta disponible. No se ha vuelto a cargar el coste al proyecto.",
  WBS_PROPOSAL_MODEL_INVALID: "La IA no devolvió una WBS válida. No se ha creado ningún borrador.",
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
  const [modelAvailable, setModelAvailable] = useState(false);
  const [provider, setProvider] = useState<"deterministic" | "model">("deterministic");
  const [requestId, setRequestId] = useState<string | null>(null);
  const [choices, setChoices] = useState<Record<string, { decision: WBSModelNodeDecision["decision"]; name?: string }>>({});
  const [pending, setPending] = useState(false);
  const [preview, setPreview] = useState<WBSProposalPreviewResponse | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const active = useRef(true);
  const requestPending = useRef(false);
  const retryModelId = useRef<string | null>(null);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    void listProviders(projectId, controller.signal).then((result) => {
      if (!controller.signal.aborted) setModelAvailable(result.providers.includes("model"));
    }).catch(() => { /* deterministic remains available */ });
    return () => controller.abort();
  }, [projectId]);
  const reviewingModel = preview?.proposal.provider === "model";
  const discardedParentConflict = reviewingModel && preview?.proposal.nodes.some(({ ref, parent_ref }) =>
    !!parent_ref && choices[parent_ref]?.decision === "discard" && choices[ref]?.decision !== "discard");
  const decisionsReady = !discardedParentConflict && !!preview && preview.proposal.nodes.every(({ ref }) => {
    const choice = choices[ref];
    return choice && (choice.decision !== "edit" || choice.name?.trim());
  }) && Object.values(choices).some((choice) => choice.decision !== "discard");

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
      if (result.stale) {
        setPreview(null);
        retryModelId.current = null;
      }
    } finally {
      requestPending.current = false;
      if (active.current) setPending(false);
    }
  }

  function generate() {
    if (!profile) return;
    setPreview(null);
    setChoices({});
    setRequestId(null);
    void run(async () => {
      const id = provider === "model" ? (retryModelId.current ??= crypto.randomUUID()) : null;
      const result = id ? await orvalApiClient<WBSProposalPreviewResponse>({
        url: `/api/v1/projects/${projectId}/wbs-proposals/preview`, method: "POST",
        data: { profile, provider, request_id: id }, timeout: LONG_REQUEST_TIMEOUT_MS,
      }) : await previewWbs(projectId, { profile, provider: "deterministic" });
      if (active.current) {
        setRequestId(id);
        setPreview(result);
      }
    });
  }

  function continueToDraft() {
    if (!preview || (reviewingModel && (!requestId || !decisionsReady))) return;
    void run(async () => {
      const request = {
        profile: preview.proposal.profile,
        expected_digest: preview.digest,
        title: `Propuesta inicial · ${profile === "epc" ? "EPC" : "Software"}`,
      };
      const result = reviewingModel && requestId ? await createModelDraft(projectId, {
        ...request, request_id: requestId,
        decisions: preview.proposal.nodes.map(({ ref }) => {
          const choice = choices[ref];
          return { ref, decision: choice.decision, ...(choice.decision === "edit" ? { name: choice.name } : {}) };
        }),
      }) : await createDraft(projectId, request);
      if (!active.current) return;
      setPreview(null);
      onDraftCreated(result.change_set_id);
    });
  }

  return (
    <section className="space-y-3 rounded border p-3" aria-labelledby="wbs-proposal-heading">
      <h3 className="font-medium" id="wbs-proposal-heading">Proponer WBS desde fuentes aprobadas</h3>
      <p className="text-sm text-muted-foreground">
        Las propuestas usan el cronograma y el presupuesto aprobados. Generarlas no crea un borrador ni cambia la WBS aprobada.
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
        {modelAvailable ? (
          <div className="space-y-1">
            <Label htmlFor="wbs-proposal-provider">Proveedor de propuestas</Label>
            <select id="wbs-proposal-provider" className="block rounded border bg-background px-3 py-2 text-sm"
              value={provider} disabled={disabled || pending} onChange={(event) => {
                setProvider(event.target.value === "model" ? "model" : "deterministic");
                retryModelId.current = null;
                setPreview(null);
                setMessage(null);
              }}>
              <option value="deterministic">Determinista</option>
              <option value="model">IA · versión preliminar</option>
            </select>
          </div>
        ) : null}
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
                {reviewingModel ? <p className="text-xs text-muted-foreground">Propuesto por C2Pro</p> : null}
                <p className="text-muted-foreground">{node.rationale}</p>
                <ul className="break-words text-muted-foreground">
                  {node.origins.map((origin) => (
                    <li key={`${origin.revision_id}:${origin.locator}`}>
                      {origin.family === "budget" ? "Presupuesto aprobado" : "Cronograma aprobado"}: {origin.locator}
                    </li>
                  ))}
                </ul>
                {reviewingModel ? (
                  <div className="mt-2 flex flex-wrap gap-2">
                    <select aria-label={`Decisión para ${node.name}`} disabled={pending || disabled}
                      value={choices[node.ref]?.decision ?? ""} className="rounded border bg-background p-1"
                      onChange={(event) => {
                        const decision = event.target.value as WBSModelNodeDecision["decision"];
                        setChoices((previous) => ({ ...previous, [node.ref]: { decision, name: node.name } }));
                      }}>
                      <option value="" disabled>Revisar nodo</option>
                      <option value="accept">Aceptar</option>
                      <option value="edit">Editar</option>
                      <option value="discard">Descartar</option>
                    </select>
                    {choices[node.ref]?.decision === "edit" ? (
                      <input aria-label={`Editar nombre de ${node.name}`} maxLength={255}
                        disabled={pending || disabled} className="min-w-0 flex-1 rounded border bg-background p-1"
                        value={choices[node.ref].name ?? ""}
                        onChange={(event) => setChoices((previous) => ({ ...previous,
                          [node.ref]: { decision: "edit", name: event.target.value },
                        }))} />
                    ) : null}
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
          {reviewingModel ? (
            <p className="text-sm text-muted-foreground">
              Si descartas un nodo padre, descarta también sus hijos o vuelve a incluir el padre. Ningún hijo se mueve ni se descarta automáticamente.
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <Button type="button" onClick={continueToDraft} disabled={disabled || pending || (reviewingModel && !decisionsReady)}>Crear borrador para editar</Button>
            <Button type="button" variant="ghost" onClick={() => { retryModelId.current = null; setPreview(null); }} disabled={disabled || pending}>Descartar propuesta</Button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
