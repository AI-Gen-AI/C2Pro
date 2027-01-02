/**
 * Test Suite ID: JAN-FS-01
 * Roadmap Reference: primera sesión guiada del comprador (criterio de enero).
 *
 * Qué pasos tiene la primera sesión de un comprador y en cuál está. Es lógica pura: recibe lo que
 * el producto ya sabe del proyecto (documentos, revisiones pendientes, WBS y paquetes) y devuelve
 * los pasos con su estado, para que la guía y sus pruebas no dependan de la interfaz.
 *
 * Los pasos siguen el camino real del producto, no uno ideal: el plan de compras exige la WBS
 * aprobada, así que ese paso va antes y con su propio texto.
 */
import { deriveTripletChecklist } from "@/components/features/documents/TripletChecklist";
import type { DocumentInfo } from "@/types/document";

export type FirstSessionStepKey =
  | "contract"
  | "schedule"
  | "budget"
  | "review"
  | "wbs"
  | "procurement";

/** `done`: hecho. `now`: es lo que toca. `later`: todavía no. */
export type FirstSessionStepState = "done" | "now" | "later";

export type FirstSessionStep = {
  key: FirstSessionStepKey;
  title: string;
  description: string;
  /** A dónde lleva el botón del paso. */
  href: string;
  actionLabel: string;
  state: FirstSessionStepState;
  /** Lo que impide darlo por hecho aunque ya se haya entrado, cuando se sabe. */
  hint?: string;
};

export type FirstSessionState = {
  steps: FirstSessionStep[];
  doneCount: number;
  total: number;
  currentKey: FirstSessionStepKey | null;
  complete: boolean;
  /** Ya hay algún documento subido: la guía deja de ser una bienvenida. */
  started: boolean;
};

/** Lectura de las decisiones de la revisión: `loading` mientras llega, `error` si falló sin datos. */
export type FirstSessionAlertsState = "loading" | "error" | "ready";

export type FirstSessionInput = {
  projectId: string;
  documents: Pick<DocumentInfo, "type" | "status" | "lifecycleStatus">[];
  /** Análisis B1 del contrato: los hallazgos se deciden uno a uno. */
  selective?: boolean;
  /** Decisiones de la revisión que siguen pendientes; null cuando no se puede saber. */
  pendingDecisions?: number | null;
  /** WBS aprobada del proyecto; null mientras no se ha leído. */
  wbsApproved?: boolean | null;
  /** Paquetes de compra registrados; null mientras no se ha leído el plan. */
  packageCount?: number | null;
  /** Cómo va la lectura de decisiones: distingue «no se sabe todavía» de «no queda ninguna». */
  alertsState?: FirstSessionAlertsState;
};

type DocumentStepKey = "contract" | "schedule" | "budget";

/**
 * Qué le pasa a un documento del trío: `missing` no está; `in_progress` está subido y todavía se está
 * leyendo; `awaiting_approval` está leído y espera una decisión; `failed` no se pudo analizar.
 */
type DocumentProgress = "missing" | "in_progress" | "awaiting_approval" | "failed" | "done";

const DOCUMENT_STEPS: Record<DocumentStepKey, { noun: string; title: string; description: string; actionLabel: string; query: string }> = {
  contract: {
    noun: "Contrato",
    title: "Sube el contrato",
    description:
      "El contrato fija los plazos y las obligaciones que C2Pro vigila. Vale PDF o Word.",
    actionLabel: "Subir el contrato",
    query: "contrato",
  },
  schedule: {
    noun: "Cronograma",
    title: "Sube el cronograma",
    description:
      "Las fechas de la obra. De aquí salen los avisos de plazo y la fecha en que hay que comprar. Excel.",
    actionLabel: "Subir el cronograma",
    query: "cronograma",
  },
  budget: {
    noun: "Presupuesto",
    title: "Sube el presupuesto",
    description:
      "Las partidas contratadas y el coste previsto. Excel, una hoja por presupuesto.",
    actionLabel: "Subir el presupuesto",
    query: "presupuesto",
  },
};

function documentsHref(projectId: string, query: string): string {
  return `/projects/${encodeURIComponent(projectId)}/documents?subir=${query}`;
}

function sectionHref(projectId: string, section: string): string {
  return `/projects/${encodeURIComponent(projectId)}/${section}`;
}

/**
 * Un documento ya subido no se pide otra vez. Mientras se lee, o cuando espera una decisión, el paso
 * lo dice y lleva a la revisión: subirlo de nuevo no adelanta nada y duplica el documento.
 */
function documentStep(
  key: DocumentStepKey,
  projectId: string,
  progress: DocumentProgress,
  alertsState: FirstSessionAlertsState,
): Omit<FirstSessionStep, "state"> {
  const base = DOCUMENT_STEPS[key];
  const reviewHref = sectionHref(projectId, "review");

  if (progress === "in_progress") {
    return {
      key,
      title: `${base.noun} en proceso`,
      description: "Lo estamos leyendo. Este paso se marca solo cuando el análisis termina.",
      href: reviewHref,
      actionLabel: "Seguir en la revisión",
      hint: "No hace falta subirlo otra vez: espera a que termine la lectura.",
    };
  }

  if (progress === "awaiting_approval") {
    return {
      key,
      title: `${base.noun} por aprobar`,
      description: "Ya está leído y espera tu decisión en la revisión.",
      href: reviewHref,
      actionLabel: "Revisar y aprobar",
      hint: awaitingApprovalHint(alertsState),
    };
  }

  return {
    key,
    title: base.title,
    description: base.description,
    actionLabel: base.actionLabel,
    href: documentsHref(projectId, base.query),
    // Un documento con error tampoco se resuelve subiéndolo a ciegas: primero, el motivo.
    hint:
      progress === "failed"
        ? "No se pudo analizar: mira el motivo en Documentos antes de subirlo otra vez."
        : undefined,
  };
}

/** Mientras la lectura de decisiones no ha llegado, el paso no afirma que no quede nada por decidir. */
function awaitingApprovalHint(alertsState: FirstSessionAlertsState): string {
  if (alertsState === "loading") return "Comprobando si queda algo por decidir.";
  if (alertsState === "error") {
    return "No se pudo comprobar si queda algo por decidir: ábrela y decídelo ahí.";
  }
  return "No hace falta subirlo otra vez.";
}

function documentProgress(slotState: string): DocumentProgress {
  if (slotState === "ready" || slotState === "analyzed") return "done";
  if (slotState === "awaiting_approval") return "awaiting_approval";
  if (slotState === "missing") return "missing";
  if (slotState === "error") return "failed";
  // `processing` y `stored_for_review`: el documento está y todavía no se puede dar por leído.
  return "in_progress";
}

/**
 * La revisión está hecha cuando los tres documentos han pasado su análisis y no queda ninguna
 * decisión por tomar: ni un documento esperando aprobación, ni hallazgos sin decidir.
 */
function reviewDone(
  checklist: ReturnType<typeof deriveTripletChecklist>,
  pendingDecisions: number | null | undefined,
  selective: boolean,
  alertsState: FirstSessionAlertsState,
): boolean {
  const anyAwaiting = checklist.slots.some((slot) => slot.state === "awaiting_approval");
  const anyFailed = checklist.slots.some((slot) => slot.state === "error");
  // La lectura de decisiones tiene que haber llegado. Con `selective` a false porque la lectura
  // está en curso o ha fallado, un proyecto con los tres documentos leídos se daba por hecho sin
  // que nadie hubiera acreditado que no queda ninguna decisión. «Desconocido» no es cero.
  const decisionsRead = alertsState === "ready";
  // En modo no selectivo no hay decisiones que esperar, pero eso solo se sabe con la lectura hecha.
  const decisionsSettled = decisionsRead && (!selective || pendingDecisions === 0);
  return checklist.complete && !anyAwaiting && !anyFailed && decisionsSettled;
}

function reviewHint(
  checklist: ReturnType<typeof deriveTripletChecklist>,
  pendingDecisions: number | null | undefined,
  alertsState: FirstSessionAlertsState,
): string | undefined {
  const failed = checklist.slots.filter((slot) => slot.state === "error").map((slot) => slot.label.toLowerCase());
  if (failed.length > 0) {
    return `${failed.join(" y ")} sin analizar: mira el motivo en Documentos antes de seguir.`;
  }
  if (pendingDecisions && pendingDecisions > 0) {
    return pendingDecisions === 1
      ? "Queda 1 hallazgo por decidir."
      : `Quedan ${pendingDecisions} hallazgos por decidir.`;
  }
  // Sin la lectura hecha, la revisión no se da por hecha y el paso lo dice en vez de callarse.
  if (alertsState === "loading") return "Comprobando si queda algo por decidir.";
  if (alertsState === "error") {
    return "No se pudo comprobar si queda algo por decidir: ábrela y decídelo ahí.";
  }
  return undefined;
}

export function deriveFirstSession(input: FirstSessionInput): FirstSessionState {
  const {
    projectId,
    documents,
    selective = false,
    pendingDecisions = null,
    alertsState = "ready",
  } = input;
  const checklist = deriveTripletChecklist(documents, { selective });
  const slotState = (type: "contract" | "budget" | "schedule") =>
    checklist.slots.find((slot) => slot.type === type)?.state ?? "missing";
  const progress = (type: DocumentStepKey) => documentProgress(slotState(type));

  const contractDone = progress("contract") === "done";
  const scheduleDone = progress("schedule") === "done";
  const budgetDone = progress("budget") === "done";
  const reviewIsDone = reviewDone(checklist, pendingDecisions, selective, alertsState);
  const wbsDone = input.wbsApproved === true;
  const procurementDone = (input.packageCount ?? 0) > 0;

  const doneByKey: Record<FirstSessionStepKey, boolean> = {
    contract: contractDone,
    schedule: scheduleDone,
    budget: budgetDone,
    review: reviewIsDone,
    wbs: wbsDone,
    procurement: procurementDone,
  };

  const reviewHintText = reviewHint(checklist, pendingDecisions, alertsState);

  const definitions: Array<Omit<FirstSessionStep, "state">> = [
    documentStep("contract", projectId, progress("contract"), alertsState),
    documentStep("schedule", projectId, progress("schedule"), alertsState),
    documentStep("budget", projectId, progress("budget"), alertsState),
    {
      key: "review",
      title: "Revisa lo que ha encontrado",
      description:
        "C2Pro propone y tú decides: aprueba o corrige lo que ha leído de cada documento antes de fiarte del diagnóstico.",
      href: sectionHref(projectId, "review"),
      actionLabel: "Abrir la revisión",
      hint: reviewIsDone ? undefined : reviewHintText,
    },
    {
      key: "wbs",
      title: "Carga la estructura de la obra",
      description:
        "Agrupa la obra en partes y apruébala: cada paquete de compra se enlaza a una de ellas.",
      href: sectionHref(projectId, "wbs"),
      actionLabel: "Abrir la estructura",
    },
    {
      key: "procurement",
      title: "Prepara el plan de compras",
      description:
        "Cada paquete con lo que cuesta y cuándo hay que comprarlo, para lanzarlo a tiempo.",
      href: sectionHref(projectId, "procurement-plan"),
      actionLabel: "Abrir el plan de compras",
      hint: wbsDone ? undefined : "Necesita la estructura de la obra aprobada (paso anterior).",
    },
  ];

  const firstPending = definitions.find((step) => !doneByKey[step.key])?.key ?? null;

  const steps: FirstSessionStep[] = definitions.map((step) => ({
    ...step,
    state: doneByKey[step.key] ? "done" : step.key === firstPending ? "now" : "later",
  }));

  const doneCount = steps.filter((step) => step.state === "done").length;

  return {
    steps,
    doneCount,
    total: steps.length,
    currentKey: firstPending,
    complete: firstPending === null,
    started: documents.length > 0,
  };
}
