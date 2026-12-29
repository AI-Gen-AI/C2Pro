/** TS-JV1-OPERATIONAL-RACI-PANEL: buyer-facing roles and whole-row editor for an approved WBS snapshot. */
"use client";

import { useRef, useState } from "react";

const categories = ["R", "A", "C", "I"] as const;
type Category = (typeof categories)[number];
const explanations: Record<Category, string> = {
  R: "Ejecuta",
  A: "Responde",
  C: "Se consulta",
  I: "Se informa",
};
type Role = { id: string; name: string } & (
  | { origin: "contract"; source: { clause: string; page: number } }
  | { origin: "accepted_proposal" }
);
type Assignment = { roleId: string; category: Category };
type ApprovedRow = {
  id: string;
  code: string;
  name: string;
  revision: number;
  assignments: readonly Assignment[];
};
export type ApprovedRaciSnapshot = {
  baselineId: string;
  roles: readonly Role[];
  rows: readonly ApprovedRow[];
};
export type SaveOperationalRaciRow = (input: {
  targetId: string;
  expectedTargetRevisionId: string;
  expectedRevision: number;
  assignments: readonly Assignment[];
}) => Promise<
  { status: "saved"; revision: number } | { status: "conflict" | "forbidden" }
>;

const buttonStyle =
  "rounded-md border border-slate-300 px-3 py-2 text-sm font-medium focus-visible:outline-2 focus-visible:outline-blue-700 disabled:cursor-not-allowed disabled:opacity-50";

export function OperationalRaciPanel({
  snapshot,
  canEdit,
  onSave,
}: {
  snapshot: ApprovedRaciSnapshot | null;
  canEdit: boolean;
  onSave: SaveOperationalRaciRow;
}) {
  return (
    <div className="mx-auto grid max-w-5xl gap-6">
      <header>
        <h1 className="text-3xl font-semibold tracking-tight">
          Roles y matriz RACI
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          Consulta los roles registrados y asigna responsabilidades a los
          paquetes de la WBS aprobada.
        </p>
      </header>
      {snapshot === null ? (
        <p className="rounded-lg border border-slate-200 p-5">
          Aprueba una WBS en este proyecto para editar sus responsabilidades.
        </p>
      ) : (
        <>
          <section
            className="rounded-lg border border-slate-200 bg-white p-4 sm:p-6"
            aria-label="Registro de roles"
          >
            <h2 className="text-lg font-semibold">Registro de roles</h2>
            {snapshot.roles.length === 0 ? (
              <p className="mt-2 text-sm text-slate-600">
                Aún no hay roles registrados. Revisa las designaciones del
                contrato o acepta una propuesta para asignar responsabilidades.
              </p>
            ) : (
              <ul className="mt-3 grid gap-3 sm:grid-cols-2">
                {snapshot.roles.map((role) => (
                  <li key={role.id} className="rounded-md bg-slate-50 p-3">
                    <p className="font-medium">{role.name}</p>
                    <p className="mt-1 text-sm text-slate-600">
                      {role.origin === "contract"
                        ? `Cláusula ${role.source.clause} · página ${role.source.page}`
                        : "Propuesto por C2Pro · aceptado"}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section
            className="rounded-lg border border-slate-200 bg-white p-4 sm:p-6"
            aria-label="Matriz de responsabilidades"
          >
            <h2 className="text-lg font-semibold">
              Matriz por paquete de trabajo
            </h2>
            <p className="mt-1 text-sm text-slate-600">
              {categories
                .map((code) => `${code}: ${explanations[code]}`)
                .join(" · ")}
            </p>
            {snapshot.rows.length === 0 ? (
              <p className="mt-4 text-sm text-slate-600">
                La WBS aprobada no tiene paquetes de trabajo para asignar.
              </p>
            ) : (
              <table
                className="mt-4 w-full table-fixed border-collapse text-left text-sm"
                aria-label="Responsabilidades por paquete de trabajo"
              >
                <thead className="bg-slate-50 text-slate-700">
                  <tr>
                    <th scope="col" className="w-1/3 p-2 sm:p-3">
                      Paquete
                    </th>
                    <th scope="col" className="p-2 sm:p-3">
                      Responsabilidades
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {snapshot.rows.map((row) => (
                    <EditableRow
                      key={JSON.stringify([
                        snapshot.baselineId,
                        row.id,
                        row.revision,
                        canEdit,
                        snapshot.roles.map(({ id }) => id),
                      ])}
                      row={row}
                      roles={snapshot.roles}
                      baselineId={snapshot.baselineId}
                      canEdit={canEdit}
                      onSave={onSave}
                    />
                  ))}
                </tbody>
              </table>
            )}
          </section>
        </>
      )}
    </div>
  );
}

function EditableRow({
  row,
  roles,
  baselineId,
  canEdit,
  onSave,
}: {
  row: ApprovedRow;
  roles: readonly Role[];
  baselineId: string;
  canEdit: boolean;
  onSave: SaveOperationalRaciRow;
}) {
  const [current, setCurrent] = useState({
    revision: row.revision,
    assignments: row.assignments,
  });
  const [draft, setDraft] = useState<Map<string, Category> | null>(null);
  const [status, setStatus] = useState<
    "idle" | "saving" | "saved" | "conflict" | "forbidden" | "unconfirmed"
  >("idle");
  const pending = useRef(false);
  const exactlyOneA =
    draft !== null &&
    [...draft.values()].filter((value) => value === "A").length === 1;
  const blocked =
    status === "conflict" || status === "forbidden" || status === "unconfirmed";

  function begin() {
    setDraft(
      new Map(
        current.assignments.map(({ roleId, category }) => [roleId, category]),
      ),
    );
    setStatus("idle");
  }

  async function save() {
    if (!canEdit || !draft || !exactlyOneA || pending.current || blocked)
      return;
    const assignments = roles.flatMap(({ id: roleId }) => {
      const category = draft.get(roleId);
      return category ? [{ roleId, category }] : [];
    });
    // Never save an incomplete row if the snapshot omitted a role that was previously assigned.
    if (assignments.length !== draft.size) {
      setStatus("conflict");
      return;
    }
    pending.current = true;
    setStatus("saving");
    try {
      const result = await onSave({
        targetId: row.id,
        expectedTargetRevisionId: baselineId,
        expectedRevision: current.revision,
        assignments,
      });
      if (result.status === "saved") {
        setCurrent({ revision: result.revision, assignments });
        setDraft(null);
      }
      setStatus(result.status);
    } catch {
      setStatus("unconfirmed");
    } finally {
      pending.current = false;
    }
  }

  const errorMessage =
    status === "conflict"
      ? "La fila o su fuente cambió. Recarga la página y revisa la versión actual."
      : status === "forbidden"
        ? "Ya no tienes permiso para editar esta fila. Recarga la página."
        : status === "unconfirmed"
          ? "No se pudo confirmar el guardado. Recarga la página antes de volver a intentarlo."
          : null;
  const assigned = roles.flatMap(({ id, name }) => {
    const value = current.assignments.find(({ roleId }) => roleId === id);
    return value ? [{ name, category: value.category, id }] : [];
  });
  return (
    <tr className="border-t border-slate-200 align-top">
      <th scope="row" className="break-words p-2 sm:p-3">
        <span className="block text-xs text-slate-600">{row.code}</span>
        {row.name}
      </th>
      <td className="p-2 sm:p-3">
        {draft === null ? (
          <>
            {assigned.length === 0 ? (
              <p className="text-slate-600">Sin asignar</p>
            ) : (
              <ul className="grid gap-1">
                {assigned.map(({ id, name, category }) => (
                  <li key={id}>
                    <span
                      className="mr-2 inline-block min-w-6 rounded bg-slate-100 px-1.5 text-center font-semibold"
                      aria-label={explanations[category]}
                    >
                      {category}
                    </span>
                    {name}
                  </li>
                ))}
              </ul>
            )}
            {canEdit && roles.length > 0 && (
              <button
                type="button"
                className={`mt-3 ${buttonStyle}`}
                onClick={begin}
              >
                Editar fila
              </button>
            )}
            {status === "saved" && (
              <p role="status" className="mt-2 text-emerald-800">
                Fila guardada
              </p>
            )}
          </>
        ) : (
          <>
            <fieldset
              disabled={status === "saving" || blocked}
              className="grid min-w-0 gap-2"
            >
              <legend className="sr-only">Asignaciones de {row.name}</legend>
              {roles.map(({ id, name }) => (
                <label
                  key={id}
                  className="grid gap-1 sm:grid-cols-2 sm:items-center"
                >
                  <span className="break-words">{name}</span>
                  <select
                    aria-label={name}
                    value={draft.get(id) ?? ""}
                    className="min-w-0 rounded-md border border-slate-300 bg-white p-2 text-slate-900 focus-visible:outline-2 focus-visible:outline-blue-700"
                    onChange={(event) => {
                      const code = categories.find(
                        (value) => value === event.target.value,
                      );
                      const next = new Map(draft);
                      if (code) next.set(id, code);
                      else next.delete(id);
                      setDraft(next);
                    }}
                  >
                    <option value="">Sin asignar</option>
                    {categories.map((code) => (
                      <option key={code} value={code}>
                        {code}: {explanations[code]}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
            </fieldset>
            {!exactlyOneA && (
              <p role="status" className="mt-2 text-amber-900">
                Debe haber exactamente un rol que responda (A).
              </p>
            )}
            {errorMessage && (
              <p role="alert" className="mt-2 text-red-800">
                {errorMessage}
              </p>
            )}
            <div className="mt-3 flex flex-wrap gap-2">
              <button
                type="button"
                className={`${buttonStyle} border-blue-800 bg-blue-800 text-white`}
                disabled={!exactlyOneA || status === "saving" || blocked}
                onClick={() => void save()}
              >
                {status === "saving" ? "Guardando…" : "Guardar fila"}
              </button>
              <button
                type="button"
                className={buttonStyle}
                disabled={status === "saving" || blocked}
                onClick={() => setDraft(null)}
              >
                Cancelar
              </button>
            </div>
          </>
        )}
      </td>
    </tr>
  );
}
