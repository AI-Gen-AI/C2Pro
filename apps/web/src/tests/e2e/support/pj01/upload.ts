/**
 * PJ-01 step 3: upload a contract through the real upload surface.
 *
 * Proves acceptance before any processing wait: the upload POST must succeed, return the
 * document id and an enqueued task id, and the dialog must close (it closes only after
 * `uploadDocument` resolved). A null task id means the processing task was never enqueued,
 * which would otherwise surface minutes later as an unexplained stuck document.
 */
import path from "node:path";

import { expect, type Page, type Response } from "@playwright/test";

import type { Pj01RunRecorder } from "./run-recorder";

/**
 * La etiqueta visible de cada tipo de documento (DocumentUploadDropzone). Se declara aquí para
 * que la prueba hable como la interfaz y no como la API.
 */
const VISIBLE_DOCUMENT_TYPE: Record<string, string> = {
  contract: "Contrato",
  budget: "Presupuesto",
  schedule: "Cronograma",
  drawing: "Plano",
  specification: "Especificación",
  technical_spec: "Especificación técnica",
  other: "Otro",
};

/** Cuánto se espera la respuesta de la subida antes de darla por perdida y fallar. */
const UPLOAD_RESPONSE_TIMEOUT_MS = 120_000;

type UploadBody = { id?: string; document_id?: string; task_id?: string | null; document_type?: string };

export interface UploadResult {
  documentId: string;
  taskId: string | null;
  httpStatus: number;
}

export async function uploadDocumentThroughUi(
  page: Page,
  recorder: Pj01RunRecorder,
  options: { projectId: string; filePath: string; documentType?: string },
): Promise<UploadResult> {
  const { projectId, filePath } = options;
  const documentType = options.documentType ?? "contract";
  const fileName = path.basename(filePath);

  await page.getByRole("button", { name: /subir documento/i }).click();
  const surface = page.getByTestId("document-upload-surface");
  await expect(surface).toBeVisible({ timeout: 15_000 });
  await page.setInputFiles('input[type="file"]', filePath);

  // The staged file's type is a Select trigger (shadcn): confirm the type the user sees and
  // change it through the visible options only when the default is not the wanted type.
  const typeControl = page.getByLabel(`Tipo de documento de ${fileName}`);
  await expect(typeControl, "the staged file must expose its document type").toBeVisible({ timeout: 15_000 });
  // El valor canónico de la API y la etiqueta que ve la persona no coinciden: el desplegable
  // escribe «Contrato», no «contract». Comparar contra el enum obligaba a abrir el desplegable
  // en cada subida y a buscar una opción con el nombre del enum, que no existe.
  const visibleLabel = VISIBLE_DOCUMENT_TYPE[documentType] ?? documentType;
  const escapedLabel = visibleLabel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const wanted = new RegExp(`^\\s*${escapedLabel}\\s*$`, "i");
  if (!wanted.test(await typeControl.innerText())) {
    await typeControl.click();
    await page.getByRole("option", { name: wanted }).click();
  }
  await expect(typeControl).toHaveText(wanted);

  const isUpload = (response: Response): boolean =>
    response.request().method() === "POST" &&
    new RegExp(`/projects/${projectId}/documents/?$`).test(new URL(response.url()).pathname);
  // The page navigates as soon as the upload is accepted, and the browser then drops the response
  // body (CDP "No resource with given identifier"). Ask for the body the moment the response
  // arrives, before any navigation can happen, instead of after waiting for it.
  const received = new Promise<{ status: number; ok: boolean; retryAfter: string | null; requestId: string | null; body: Promise<UploadBody | null> }>((resolve) => {
    const onResponse = (response: Response): void => {
      if (!isUpload(response)) return;
      page.off("response", onResponse);
      resolve({
        status: response.status(),
        ok: response.ok(),
        retryAfter: response.headers()["retry-after"] ?? null,
        requestId: response.headers()["x-request-id"] ?? null,
        body: response.json().then(
          (parsed) => parsed as UploadBody,
          () => null,
        ),
      });
    };
    page.on("response", onResponse);
  });
  await page.getByRole("button", { name: /^subir 1 archivo$/i }).click();
  // Una subida sin respuesta es un fallo, no una tolerancia: el diálogo se queda abierto con
  // «No se pudo completar la subida» a la vista y el recorrido no puede seguir como si nada.
  const accepted = await Promise.race([
    received,
    new Promise<never>((_, reject) =>
      setTimeout(
        () =>
          reject(
            new Error(
              `PJ01_UPLOAD_NO_RESPONSE: ${fileName}: sin respuesta del servidor en ${UPLOAD_RESPONSE_TIMEOUT_MS} ms`,
            ),
          ),
        UPLOAD_RESPONSE_TIMEOUT_MS,
      ),
    ),
  ]);
  if (!accepted.ok) {
    throw new Error(
      `PJ01_UPLOAD_REJECTED: HTTP ${accepted.status} for ${fileName} (retry-after=${accepted.retryAfter ?? "none"}, request-id=${accepted.requestId ?? "none"})`,
    );
  }
  // El diálogo se cierra cuando la subida se acepta. Si sigue abierto, la subida no está aceptada.
  await expect(
    surface,
    "el diálogo de subida tiene que cerrarse cuando el servidor acepta el archivo",
  ).toBeHidden({ timeout: 60_000 });

  const body = await accepted.body;
  if (!body) throw new Error("PJ01_UPLOAD_BODY_UNREADABLE: the accepted upload response could not be read");
  const documentId = body.id ?? body.document_id;
  if (!documentId) throw new Error("PJ01_UPLOAD_NO_DOCUMENT_ID: the upload response carried no document id");
  if (body.document_type !== documentType) {
    throw new Error(`PJ01_UPLOAD_TYPE_MISMATCH: ${fileName}: expected ${documentType}, server returned ${String(body.document_type)}`);
  }

  const taskId = body.task_id ?? null;
  if (!taskId) {
    recorder.violation(
      "UPLOAD_NOT_ENQUEUED",
      "upload accepted but task_id is null: processing was never enqueued and the user is not told",
    );
  }
  recorder.record("documentId", documentId);
  recorder.record("uploadTaskEnqueued", Boolean(taskId));
  return { documentId, taskId, httpStatus: accepted.status };
}
