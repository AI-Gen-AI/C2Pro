import Link from "next/link";
import type { ExposureDimension, ExposurePair, ExposureSummary } from "@/lib/api/contracts";

const DIMENSIONS: readonly ExposureDimension[] = ["SCOPE", "BUDGET", "TIME", "TECHNICAL", "LEGAL", "QUALITY"];
const LABELS: Record<ExposureDimension, string> = {
  SCOPE: "Alcance", BUDGET: "Presupuesto", TIME: "Plazo", TECHNICAL: "Técnico", LEGAL: "Legal", QUALITY: "Calidad",
};
const PENDING: Record<string, string> = {
  PENDING_APPROVAL: "Pendiente de aprobación final",
  COVERAGE_GAPS: "Faltan secciones obligatorias por cubrir",
  EVALUATION_PENDING: "Evaluación actual pendiente",
  CALIBRATION_PENDING: "Sin calibrar",
};
const EMPTY: ExposurePair = { validated: null, projected: null, pending_reason: null };

type ExposureReadModel = {
  project_id: string;
  exposure?: unknown;
  evaluation_is_stale?: boolean;
};

function numeric(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 100 ? value : null;
}

function validPair(pair: ExposurePair | null | undefined): pair is ExposurePair {
  return !!pair &&
    (pair.validated === null || numeric(pair.validated) !== null) &&
    (pair.projected === null || numeric(pair.projected) !== null) &&
    (pair.pending_reason == null || typeof pair.pending_reason === "string") &&
    (pair.validated === null || pair.projected === null || pair.projected >= pair.validated);
}

/** Higher exposure is worse: amber from 30, red from 60. Presentation only; no score is computed here. */
function tone(value: string): string {
  const n = Number(value);
  if (!Number.isFinite(n) || value.trim() === "") return "";
  if (n >= 60) return "text-destructive";
  return n >= 30 ? "text-amber-600" : "";
}

function withheld(reason: string | null): string {
  return reason !== null && Object.hasOwn(PENDING, reason) ? "PENDIENTE" : "DESCONOCIDO";
}

function explanation(reason: string | null): string {
  if (reason === "INSUFFICIENT_EVIDENCE") return "Evidencia insuficiente";
  return reason !== null && Object.hasOwn(PENDING, reason) ? PENDING[reason] : "Sin valor evaluado";
}

const NO_FINDINGS = "Sin hallazgos en esta área";

function pairView(pair: ExposurePair, fresh: boolean, stale: boolean, headline: boolean) {
  const validated = numeric(pair.validated);
  const projected = numeric(pair.projected);
  const reason = typeof pair.pending_reason === "string" ? pair.pending_reason : null;
  // A stale or unidentified approved-revision evaluation is not a current validated value.
  // Never synthesize a projected score from it; a supplied projection has its own server basis.
  const hideValidated = !fresh && validated !== null;
  const staleHeadline = headline && stale && reason !== "COVERAGE_GAPS" && reason !== "PENDING_APPROVAL";
  const coverageWithheld = headline && reason === "COVERAGE_GAPS";
  const vReason = coverageWithheld ? reason : hideValidated || staleHeadline ? "EVALUATION_PENDING" : reason;
  const shownValidated = fresh && !coverageWithheld ? validated : null;
  // A dimension the server says has no mapped finding is an answer, not an unknown: "Sin hallazgos en esta área".
  // Stale, unestablished or withheld evaluations keep their PENDIENTE / DESCONOCIDO semantics.
  const noFindings = (value: number | null, why: string | null) =>
    !headline && fresh && value === null && why === "INSUFFICIENT_EVIDENCE";
  const noValidated = noFindings(shownValidated, vReason);
  const noProjected = noFindings(projected, reason);
  const notes = new Set<string>();
  if (shownValidated === null && !noValidated) notes.add(explanation(vReason));
  if (projected === null && !noProjected) notes.add(explanation(reason));
  const text = (value: number | null, why: string | null, none: boolean) =>
    value !== null ? String(value) : none ? NO_FINDINGS : withheld(why);
  return {
    validated: text(shownValidated, vReason, noValidated),
    projected: text(projected, reason, noProjected),
    noFindings: noValidated && noProjected,
    validatedTone: shownValidated === null ? "" : tone(String(shownValidated)),
    projectedTone: projected === null ? "" : tone(String(projected)),
    reason: [...notes].join("; "),
  };
}

/** True when the read model carries at least one numeric exposure value (validated or projected). */
export function exposureHasValues(exposure: unknown): boolean {
  const model = exposure as ExposureSummary | null | undefined;
  if (!model) return false;
  const pairs = [model, ...(Array.isArray(model.sub_scores) ? model.sub_scores : [])];
  return pairs.some((pair) => pair && (numeric(pair.validated) !== null || numeric(pair.projected) !== null));
}

/** A22: the exposure read model is authoritative. No score formula or thresholds in the browser. */
export function ExposurePanel({ summary }: Readonly<{ summary: ExposureReadModel }>) {
  // The generated Orval boundary is optional and may be absent while the flag
  // is off. Treat it as untrusted wire data and render an explicit unavailable
  // state rather than hiding the module or inferring a score.
  const exposure = summary.exposure as ExposureSummary | null | undefined;
  const rows = exposure?.sub_scores;
  const complete = validPair(exposure) && Array.isArray(rows) && rows.length === DIMENSIONS.length &&
    DIMENSIONS.every((dimension, i) => rows[i]?.dimension === dimension && validPair(rows[i]));
  const fresh = summary.evaluation_is_stale === false;
  const stale = summary.evaluation_is_stale === true;
  const uncalibrated = complete && [exposure, ...rows].some(pair => pair.pending_reason === "CALIBRATION_PENDING");
  const headline = pairView(complete ? exposure : EMPTY, fresh, stale, true);
  const rowViews = DIMENSIONS.map((_, i) => pairView(complete ? rows[i] : EMPTY, fresh, stale, false));
  // The reason column only exists when at least one row has something to explain.
  const showReason = rowViews.some((view) => view.reason !== "");
  const unscored = complete && typeof exposure?.unscored_pending_count === "number" && exposure.unscored_pending_count > 0
    ? exposure.unscored_pending_count : 0;
  const incomplete = complete && exposure?.coverage_incomplete === true;
  const unexamined = incomplete && typeof exposure?.unexamined_pages === "number" && exposure.unexamined_pages > 0
    ? exposure.unexamined_pages : null;

  return (
    <section aria-label="Exposición del proyecto" className="space-y-4 rounded-md border bg-card p-4 shadow-sm" data-testid="exposure-panel">
      <div className="space-y-1">
        <h3 className="text-lg font-semibold">Exposición del proyecto</h3>
        <p className="text-sm text-muted-foreground" data-testid="exposure-explainer">
          <span className="font-medium text-foreground">¿Qué mide?</span> Índice de 0 a 100 que indica el nivel de riesgo identificado en cada área del proyecto; no representa un importe económico ni una probabilidad.
        </p>
        <p className="text-sm text-muted-foreground" data-testid="exposure-validated-help">
          <span className="font-medium text-foreground">Validada:</span> exposición correspondiente a los riesgos ya aceptados o confirmados.
        </p>
        <p className="text-sm text-muted-foreground" data-testid="exposure-projected-help">
          <span className="font-medium text-foreground">Proyectada:</span> exposición que incluye también los riesgos identificados pendientes de revisión.
        </p>
        {uncalibrated && <p className="mt-1 text-sm font-medium">Sin calibrar</p>}
        {!complete && <p role="status" className="text-sm text-muted-foreground">No disponible: sin datos de exposición; no se muestran valores numéricos.</p>}
        {!fresh && <p className="text-sm text-muted-foreground">{stale ? "La evaluación está desactualizada." : "No se ha podido confirmar que la evaluación esté al día."} Se ocultan los valores validados actuales.</p>}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="rounded border p-3">
          <p className="text-xs text-muted-foreground">Exposición validada</p>
          <p className={`text-2xl font-semibold tabular-nums ${headline.validatedTone}`} data-testid="exposure-validated">{headline.validated}</p>
        </div>
        <div className="rounded border border-dashed p-3">
          <p className="text-xs text-muted-foreground">Exposición proyectada · provisional</p>
          <p className={`text-2xl font-semibold tabular-nums ${headline.projectedTone}`} data-testid="exposure-projected">{headline.projected}</p>
        </div>
      </div>
      {incomplete && (
        <p role="note" className="text-sm font-medium text-amber-600" data-testid="exposure-coverage-incomplete">
          Análisis con páginas no examinadas{unexamined !== null ? ` (${unexamined})` : ""}: la exposición puede estar infravalorada.
        </p>
      )}
      {unscored > 0 && (
        <p role="note" className="text-sm text-muted-foreground" data-testid="exposure-unscored">
          {unscored === 1 ? "1 hallazgo pendiente sin gravedad" : `${unscored} hallazgos pendientes sin gravedad`}: no incluidos en la proyección.
        </p>
      )}
      {headline.reason && <p className="text-sm text-muted-foreground" data-testid="exposure-reason">{headline.reason}</p>}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead><tr className="border-b"><th scope="col" className="p-2">Dimensión</th><th scope="col" className="p-2">Validada</th><th scope="col" className="p-2">Proyectada</th>{showReason && <th scope="col" className="p-2">Motivo de la omisión</th>}</tr></thead>
          <tbody>{DIMENSIONS.map((dimension, i) => {
            const view = rowViews[i];
            return <tr key={dimension} data-testid={`exposure-dimension-${dimension}`} className="border-b last:border-b-0">
              <th scope="row" className="p-2 font-medium">{LABELS[dimension]}</th>
              {view.noFindings
                ? <td colSpan={2} className="p-2 text-muted-foreground">{NO_FINDINGS}</td>
                : <><td className={`p-2 tabular-nums ${view.validatedTone}`}>{view.validated}</td><td className={`p-2 tabular-nums ${view.projectedTone}`}>{view.projected}</td></>}
              {showReason && <td className="p-2 text-xs text-muted-foreground">{view.reason || "—"}</td>}
            </tr>;
          })}</tbody>
        </table>
      </div>
      <div className="border-t pt-3 text-sm" data-testid="exposure-coverage">
        <p className="text-muted-foreground">Los resultados se limitan a la documentación analizada; la ausencia de hallazgos no garantiza la ausencia de riesgos.</p>
        <Link href={`/projects/${summary.project_id}/documents`} className="text-primary underline">Ver cobertura de documentos</Link>
      </div>
    </section>
  );
}
