"use client";

/**
 * Punto 3 (a): administración del consentimiento de IA del proyecto.
 *
 * Autoriza que los documentos de ESTE proyecto se envíen al proveedor externo de IA para
 * analizarlos. Es una decisión por proyecto, no por documento, y la toma un administrador de IA
 * asignado al proyecto. Sin ella, C2Pro no manda nada y los documentos quedan "Bloqueado: falta
 * autorización de IA".
 *
 * La pantalla no adivina el estado: lo lee de la API, que lo deriva de las decisiones
 * append-only. Si el usuario no es administrador, ve el estado y a quién pedírselo, sin acciones.
 */

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { AlertTriangle, CheckCircle2, Clock, ShieldOff } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { apiClient } from "@/lib/api/client";
import { showToast } from "@/lib/ui/toast";

export type EffectiveConsent = "never" | "granted" | "revoked" | "expired" | "synthetic";

export type AvailableAuthorization = {
  id: string;
  evidence_locator: string;
  valid_from: string;
  valid_until: string;
};

export type ProjectAiAuthorizationState = {
  project_id: string;
  effective: EffectiveConsent;
  last_decision_kind: string | null;
  last_decision_at: string | null;
  last_decision_authorization_ref: string | null;
  caller_is_project_ai_admin: boolean;
  available_authorizations: AvailableAuthorization[];
  assigned_admins: number;
  // Marca de proyecto sintético/de prueba (ADR-038): exime de la autorización de cliente, no del
  // resto de la puerta. Quién la puso solo lo ve un administrador de IA del proyecto.
  synthetic_declared?: boolean;
  synthetic_declared_at?: string | null;
  synthetic_declared_by?: string | null;
};

const STATE_LABELS: Record<EffectiveConsent, string> = {
  never: "Sin autorizar",
  synthetic: "Proyecto sintético",
  granted: "Autorizado",
  revoked: "Revocado",
  expired: "Caducado",
};

const STATE_HELP: Record<EffectiveConsent, string> = {
  synthetic:
    "Este proyecto está marcado como sintético, así que sus documentos se envían al proveedor externo de IA sin autorización de cliente. Sigue haciendo falta que el destino de IA del proyecto esté habilitado.",
  never:
    "Este proyecto todavía no ha autorizado el análisis con IA. Los documentos se guardan y se leen, pero no se analizan.",
  granted:
    "Los documentos de este proyecto pueden enviarse al proveedor externo de IA para analizarlos.",
  revoked:
    "La autorización se revocó. Los documentos nuevos no se analizan hasta que se autorice otra vez.",
  expired:
    "La autorización de cliente venció. Hace falta una autorización vigente para volver a analizar.",
};

function formatInstant(value: string | null): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleString("es-ES", { dateStyle: "medium", timeStyle: "short" });
}

function StateIcon({ state }: Readonly<{ state: EffectiveConsent }>) {
  if (state === "granted" || state === "synthetic") {
    return <CheckCircle2 className="h-5 w-5 text-primary" />;
  }
  if (state === "revoked" || state === "expired") {
    return <ShieldOff className="h-5 w-5 text-destructive" />;
  }
  return <Clock className="h-5 w-5 text-muted-foreground" />;
}

export default function ProjectAiConsentPage() {
  const params = useParams();
  const projectId = params.id as string;
  const [state, setState] = useState<ProjectAiAuthorizationState | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string>("");
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await apiClient.get<ProjectAiAuthorizationState>(
        `/projects/${projectId}/document-ai-authorization`,
      );
      setState(response.data);
      setSelected(response.data.available_authorizations[0]?.id ?? "");
    } catch {
      setError("No se pudo leer el estado de la autorización de IA de este proyecto.");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  const grant = async () => {
    if (!selected) return;
    setSaving(true);
    try {
      await apiClient.post(`/projects/${projectId}/document-ai-authorization/grant`, {
        customer_authorization_ref: selected,
      });
      showToast("Autorización de IA concedida para este proyecto.");
      await load();
    } catch {
      showToast("No se pudo conceder la autorización. Inténtalo de nuevo o avisa a soporte.");
    } finally {
      setSaving(false);
    }
  };

  const revoke = async () => {
    setSaving(true);
    try {
      await apiClient.post(`/projects/${projectId}/document-ai-authorization/revoke`, {
        reason: "customer_withdrew",
      });
      showToast(
        "Autorización de IA revocada. Desde ahora hace falta una autorización vigente para analizar con IA.",
      );
      await load();
    } catch {
      showToast("No se pudo revocar la autorización. Inténtalo de nuevo o avisa a soporte.");
    } finally {
      setSaving(false);
    }
  };

  const isAdmin = state?.caller_is_project_ai_admin === true;
  const authorizations = state?.available_authorizations ?? [];

  return (
    <div className="space-y-6" data-testid="project-ai-consent-page">
      <div className="space-y-1">
        <Button variant="outline" size="sm" asChild className="mb-2 rounded-xl">
          <Link href={`/projects/${projectId}/settings`}>Volver a ajustes</Link>
        </Button>
        <h1 className="text-3xl font-bold tracking-tight">Autorización de IA</h1>
        <p className="text-muted-foreground">
          {state?.effective === "synthetic"
            ? "Este proyecto está marcado como sintético, así que no necesita autorización de cliente para analizar con IA. Aquí se ve el estado de la autorización de cliente, por si deja de ser un proyecto de prueba."
            : "Permite que C2Pro envíe los documentos de este proyecto al proveedor externo de IA para analizarlos. Se decide una vez por proyecto, no por documento."}
        </p>
      </div>

      {loading ? (
        <Card>
          <CardContent className="py-8 text-sm text-muted-foreground">
            Cargando el estado de la autorización…
          </CardContent>
        </Card>
      ) : error ? (
        <Card>
          <CardContent className="space-y-3 py-8" data-testid="project-ai-consent-error">
            <p className="flex items-center gap-2 text-sm text-destructive">
              <AlertTriangle className="h-4 w-4" />
              {error}
            </p>
            <Button variant="outline" size="sm" onClick={() => void load()}>
              Volver a intentar
            </Button>
          </CardContent>
        </Card>
      ) : state ? (
        <>
          {state.synthetic_declared ? (
            <Card data-testid="project-ai-consent-synthetic">
              <CardContent className="space-y-2 py-4 text-sm text-muted-foreground">
                <p className="flex flex-wrap items-center gap-2 font-medium text-foreground">
                  <Badge variant="outline">Proyecto sintético</Badge>
                  <span>
                    {state.effective === "synthetic"
                      ? "Este proyecto está marcado como proyecto de prueba con datos sintéticos, así que no necesita autorización de cliente para analizar con IA."
                      : "Este proyecto está marcado como proyecto de prueba, pero tiene historial de autorización de cliente: mientras lo tenga, la marca no exime y hace falta una autorización vigente."}
                  </span>
                </p>
                {state.effective === "synthetic" ? (
                  <p data-testid="project-ai-consent-synthetic-no-real-data">
                    No subas documentos reales a un proyecto sintético: la marca supone que no
                    contiene datos de ningún cliente.
                  </p>
                ) : null}
                <p>
                  La marca la pone operación y queda registrada
                  {state.synthetic_declared_by ? ` por ${state.synthetic_declared_by}` : ""}
                  {formatInstant(state.synthetic_declared_at ?? null)
                    ? ` el ${formatInstant(state.synthetic_declared_at ?? null)}`
                    : ""}
                  . Sigue haciendo falta que el destino de IA del proyecto esté habilitado: sin eso
                  no sale ningún documento.
                </p>
              </CardContent>
            </Card>
          ) : null}
          <Card>
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between gap-3">
                <CardTitle className="text-sm font-semibold">Estado actual</CardTitle>
                <Badge
                  variant={state.effective === "granted" ? "default" : "outline"}
                  data-testid="project-ai-consent-state"
                >
                  <StateIcon state={state.effective} />
                  <span className="ml-1">{STATE_LABELS[state.effective]}</span>
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="space-y-2 text-sm text-muted-foreground">
              <p data-testid="project-ai-consent-help">{STATE_HELP[state.effective]}</p>
              {formatInstant(state.last_decision_at) ? (
                <p data-testid="project-ai-consent-last-decision">
                  Última decisión: {formatInstant(state.last_decision_at)}
                  {state.last_decision_kind === "revoke" ? " (revocación)" : " (concesión)"}
                </p>
              ) : null}
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="text-sm font-semibold">Quién puede cambiarlo</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-sm text-muted-foreground">
              <p data-testid="project-ai-consent-admins">
                {state.assigned_admins > 0
                  ? `Hay ${state.assigned_admins} administrador(es) de IA asignados a este proyecto.`
                  : "Este proyecto todavía no tiene ningún administrador de IA asignado."}
              </p>
              {!isAdmin ? (
                <p data-testid="project-ai-consent-not-admin">
                  Solo un administrador de IA de este proyecto puede autorizar o revocar. Pídeselo
                  indicando el identificador del proyecto: {state.project_id}
                </p>
              ) : null}
            </CardContent>
          </Card>

          {isAdmin ? (
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-sm font-semibold">Decisión</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                {authorizations.length > 0 ? (
                  <div className="space-y-2">
                    <label className="text-sm font-medium" htmlFor="authorization-select">
                      Autorización de cliente que ampara el envío
                    </label>
                    <Select value={selected} onValueChange={setSelected}>
                      <SelectTrigger id="authorization-select" data-testid="project-ai-consent-select">
                        <SelectValue placeholder="Elige una autorización vigente" />
                      </SelectTrigger>
                      <SelectContent>
                        {authorizations.map((authorization) => (
                          <SelectItem key={authorization.id} value={authorization.id}>
                            {authorization.evidence_locator} · hasta{" "}
                            {new Date(authorization.valid_until).toLocaleDateString("es-ES")}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                ) : (
                  <p className="text-sm text-muted-foreground" data-testid="project-ai-consent-no-evidence">
                    No hay ninguna autorización de cliente vigente registrada para este proyecto. La
                    registra el equipo de operación con el contrato de tratamiento firmado; hasta
                    entonces no se puede autorizar el análisis con IA.
                  </p>
                )}
                <div className="flex flex-wrap gap-2">
                  <Button
                    onClick={() => void grant()}
                    disabled={saving || authorizations.length === 0 || !selected}
                    data-testid="project-ai-consent-grant"
                  >
                    Autorizar la IA en este proyecto
                  </Button>
                  {state.effective === "granted" ? (
                    <Button
                      variant="outline"
                      onClick={() => void revoke()}
                      disabled={saving}
                      data-testid="project-ai-consent-revoke"
                    >
                      Revocar
                    </Button>
                  ) : null}
                </div>
              </CardContent>
            </Card>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
