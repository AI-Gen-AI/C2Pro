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
};

const DOCUMENT_STEPS: Record<"contract" | "schedule" | "budget", { title: string; description: string; actionLabel: string; query: string }> = {
  contract: {
    title: "Sube el contrato",
    description:
      "El contrato fija los plazos y las obligaciones que C2Pro vigila. Vale PDF o Word.",
    actionLabel: "Subir el contrato",
    query: "contrato",
  },
  schedule: {
    title: "Sube el cronograma",
    description:
      "Las fechas de la obra. De aquí salen los avisos de plazo y la fecha en que hay que comprar. Excel.",
    actionLabel: "Subir el cronograma",
    query: "cronograma",
  },
  budget: {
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
 * La revisión está hecha cuando los tres documentos han pasado su análisis y no queda ninguna
 * decisión por tomar: ni un documento esperando aprobación, ni hallazgos sin decidir.
 */
function reviewDone(
  checklist: ReturnType<typeof deriveTripletChecklist>,
  pendingDecisions: number | null | undefined,
  selective: boolean,
): boolean {
  const anyAwaiting = checklist.slots.some((slot) => slot.state === "awaiting_approval");
  const anyFailed = checklist.slots.some((slot) => slot.state === "error");
  // «Desconocido» no es cero: mientras la lectura de hallazgos no haya llegado (carga o error sin
  // datos), la revisión no se da por hecha, porque nadie ha acreditado que no queden decisiones.
  // En modo no selectivo no hay decisiones que esperar.
  const decisionsSettled = !selective || pendingDecisions === 0;
  return checklist.complete && !anyAwaiting && !anyFailed && decisionsSettled;
}

function reviewHint(
  checklist: ReturnType<typeof deriveTripletChecklist>,
  pendingDecisions: number | null | undefined,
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
  return undefined;
}

export function deriveFirstSession(input: FirstSessionInput): FirstSessionState {
  const { projectId, documents, selective = false, pendingDecisions = null } = input;
  const checklist = deriveTripletChecklist(documents, { selective });
  const slotState = (type: "contract" | "budget" | "schedule") =>
    checklist.slots.find((slot) => slot.type === type)?.state ?? "missing";

  const contractDone = ["ready", "analyzed"].includes(slotState("contract"));
  const scheduleDone = slotState("schedule") === "ready";
  const budgetDone = slotState("budget") === "ready";
  const reviewIsDone = reviewDone(checklist, pendingDecisions, selective);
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

  const reviewHintText = reviewHint(checklist, pendingDecisions);

  const definitions: Array<Omit<FirstSessionStep, "state">> = [
    {
      key: "contract",
      ...DOCUMENT_STEPS.contract,
      href: documentsHref(projectId, DOCUMENT_STEPS.contract.query),
    },
    {
      key: "schedule",
      ...DOCUMENT_STEPS.schedule,
      href: documentsHref(projectId, DOCUMENT_STEPS.schedule.query),
    },
    {
      key: "budget",
      ...DOCUMENT_STEPS.budget,
      href: documentsHref(projectId, DOCUMENT_STEPS.budget.query),
    },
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
