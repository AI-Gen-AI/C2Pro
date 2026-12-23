"use client";

import { useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import type { WBSTreeItem } from "@/hooks/useWBSTree";
import type {
  CreateProcurementPackage,
  PackageSourcingStrategy,
  ProcurementComponentInput,
  ProcurementIncotermCode,
} from "@/lib/api/generated/models";
import { SOURCING_LABELS } from "./ProcurementPackageCards";

const CONTROL = "min-h-10 w-full rounded-md border bg-background px-3 text-sm";
const INCOTERMS: ProcurementIncotermCode[] = [
  "EXW",
  "FCA",
  "CPT",
  "CIP",
  "DAP",
  "DPU",
  "DDP",
  "FAS",
  "FOB",
  "CFR",
  "CIF",
];

export function PackageEntry({
  nodes,
  pending,
  failed,
  onCancel,
  onSave,
}: {
  nodes: WBSTreeItem[];
  pending: boolean;
  failed: boolean;
  onCancel: () => void;
  onSave: (body: CreateProcurementPackage) => void;
}) {
  const heading = useId();
  const [incoterm, setIncoterm] = useState<ProcurementIncotermCode | "">("");
  const [components, setComponents] = useState<
    Array<
      Omit<ProcurementComponentInput, "strategy"> & {
        key: number;
        strategy: PackageSourcingStrategy | "";
      }
    >
  >([]);
  const [nextKey, setNextKey] = useState(0);
  const update = (key: number, fields: Partial<ProcurementComponentInput>) =>
    setComponents((previous) =>
      previous.map((item) =>
        item.key === key ? { ...item, ...fields } : item,
      ),
    );
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const text = (field: string) => String(values.get(field) ?? "").trim();
    const reference = text("reference"),
      name = text("name"),
      node = text("node");
    if (!reference || !name || !nodes.some((v) => v.id === node)) return;
    const parts: ProcurementComponentInput[] = [];
    for (const item of components) {
      if (!item.reference.trim() || !item.name.trim() || !item.strategy) return;
      parts.push({
        reference: item.reference.trim(),
        name: item.name.trim(),
        strategy: item.strategy,
      });
    }
    if (incoterm && !text("place")) return;
    onSave({
      reference,
      name,
      wbs_node_id: node,
      incoterm: incoterm ? { code: incoterm, place: text("place") } : null,
      components: parts,
    });
  };
  return (
    <form
      onSubmit={submit}
      aria-labelledby={heading}
      className="space-y-4 rounded-lg border p-4 md:p-5"
    >
      <h3 id={heading} className="font-semibold">
        Nuevo paquete de compra
      </h3>
      {failed ? (
        <p
          role="alert"
          className="rounded-md border border-destructive p-3 text-sm"
        >
          No se pudo guardar. Comprueba la referencia y que el nodo sigue en la
          WBS aprobada.
        </p>
      ) : null}
      <fieldset disabled={pending} className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1 text-sm">
            Referencia
            <input
              name="reference"
              className={CONTROL}
              required
              maxLength={80}
            />
          </label>
          <label className="space-y-1 text-sm">
            Nombre del paquete
            <input name="name" className={CONTROL} required maxLength={255} />
          </label>
          <label className="space-y-1 text-sm sm:col-span-2">
            Nodo WBS aprobado
            <select name="node" className={CONTROL} required defaultValue="">
              <option value="" disabled>
                Selecciona un nodo
              </option>
              {nodes.map((node) => (
                <option key={node.id} value={node.id}>
                  {node.code} · {node.name}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-sm">
            Incoterm 2020
            <select
              className={CONTROL}
              value={incoterm}
              onChange={(event) =>
                setIncoterm(event.target.value as ProcurementIncotermCode | "")
              }
            >
              <option value="">Sin informar</option>
              {INCOTERMS.map((term) => (
                <option key={term}>{term}</option>
              ))}
            </select>
          </label>
          {incoterm ? (
            <label className="space-y-1 text-sm">
              Lugar pactado
              <input
                name="place"
                className={CONTROL}
                required
                maxLength={255}
              />
            </label>
          ) : null}
        </div>
        <div className="flex items-center justify-between gap-2">
          <h4 className="text-sm font-semibold">Componentes</h4>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={components.length >= 200}
            onClick={() => {
              setComponents((items) => [
                ...items,
                {
                  key: nextKey,
                  reference: "",
                  name: "",
                  strategy: "",
                },
              ]);
              setNextKey(nextKey + 1);
            }}
          >
            Añadir componente
          </Button>
        </div>
        {components.map(({ key, ...component }, index) => (
          <fieldset
            key={key}
            className="grid gap-2 rounded-md border p-3 sm:grid-cols-3"
          >
            <legend className="px-1 text-sm">Componente {index + 1}</legend>
            <label className="space-y-1 text-sm">
              Referencia
              <input
                className={CONTROL}
                required
                maxLength={80}
                value={component.reference}
                onChange={(e) => update(key, { reference: e.target.value })}
              />
            </label>
            <label className="space-y-1 text-sm">
              Nombre
              <input
                className={CONTROL}
                required
                maxLength={255}
                value={component.name}
                onChange={(e) => update(key, { name: e.target.value })}
              />
            </label>
            <label className="space-y-1 text-sm">
              Estrategia
              <select
                className={CONTROL}
                value={component.strategy}
                required
                onChange={(e) =>
                  update(key, {
                    strategy: e.target.value as PackageSourcingStrategy,
                  })
                }
              >
                <option value="" disabled>
                  Selecciona una estrategia
                </option>
                {Object.entries(SOURCING_LABELS).map(([id, label]) => (
                  <option key={id} value={id}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-label={`Quitar componente ${index + 1}`}
              onClick={() =>
                setComponents((items) =>
                  items.filter((item) => item.key !== key),
                )
              }
            >
              Quitar
            </Button>
          </fieldset>
        ))}
        <div className="flex flex-wrap gap-2">
          <Button type="submit">
            {pending ? "Guardando…" : "Guardar paquete"}
          </Button>
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancelar
          </Button>
        </div>
      </fieldset>
    </form>
  );
}
