"use client";

import { useId, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";

/**
 * Los importes viajan como cadena decimal (`"1000.00"`), no como número: son `Decimal` en
 * el dominio y el navegador no debe redondearlos. Aquí solo se muestran y se envían tal cual.
 */
export type Money = string;

export interface CostLine {
  item_code: string;
  parent_item_code: string | null;
  amount: Money;
  /** La moneda de la propia linea; null o ausente es «sin dato», nunca la del paquete. */
  currency?: string | null;
}

/** Una partida contratada del proyecto: de estas cuelga cada línea de coste. */
export interface ContractedPartOption {
  item_code: string;
  description?: string | null;
  amount: Money;
  currency: string;
}

export interface PackageCosts {
  currency: string;
  contracted: Money | null;
  forecast: Money | null;
  purchased: Money | null;
  variance_vs_forecast: Money | null;
  margin_vs_contracted: Money | null;
  unbudgeted_cost: Money | null;
  lines?: CostLine[];
}

export interface CostsByPackage {
  package_id: string;
  /** Referencia visible del paquete (nunca su identificador). */
  reference: string;
  costs: PackageCosts;
}

export interface CostsByNode {
  node_id: string;
  /** Código y nombre del nodo de la WBS aprobada. */
  label: string;
  costs: PackageCosts;
}

const CONTROL = "min-h-10 w-full rounded-md border bg-background px-3 text-sm";
const CELL = "px-3 py-2 text-right tabular-nums";
const HEAD = "px-3 py-2 text-right text-xs font-medium uppercase tracking-wide text-muted-foreground";

const SIN_DATO = "sin dato";

/**
 * Formato español escrito a mano: punto de millares y coma decimal. No se usa
 * `Intl.NumberFormat` porque su resultado depende de los datos de idioma del entorno y el
 * mismo importe tiene que verse igual en el navegador, en las pruebas y en el servidor.
 */
function groupThousands(digits: string): string {
  // Sin expresión regular: la de antes tenía retroceso superlineal (Sonar S8786) y aquí
  // solo hacen falta tres cifras por grupo contadas desde el final.
  let grouped = "";
  for (let index = 0; index < digits.length; index += 1) {
    const remaining = digits.length - index;
    grouped += digits[index];
    if (remaining > 1 && remaining % 3 === 1) grouped += ".";
  }
  return grouped;
}

export function formatMoney(value: Money | null, currency: string | null | undefined): string {
  if (value === null) return SIN_DATO;
  // Sin moneda acreditada no hay importe que enseñar: «sin dato», nunca la del paquete.
  if (!currency) return SIN_DATO;
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value.trim());
  if (match === null) return SIN_DATO;
  const [, sign, whole, decimals = ""] = match;
  const fraction = (decimals + "00").slice(0, 2);
  return `${sign}${groupThousands(whole)},${fraction} ${currency}`;
}

export function formatSignedMoney(value: Money | null, currency: string): string {
  if (value === null) return SIN_DATO;
  const text = formatMoney(value, currency);
  if (text === SIN_DATO) return SIN_DATO;
  return value.trim().startsWith("-") || /^0(\.0+)?$/.test(value.trim()) ? text : `+${text}`;
}

/**
 * Cómo se lee una partida en el selector: código, nombre y su importe contratado. El código
 * solo no basta para un director de compras, y el nombre solo tampoco: los dos, con el dinero.
 */
export function contractedPartLabel(part: ContractedPartOption): string {
  const money = formatMoney(part.amount, part.currency);
  const description = part.description?.trim();
  return description ? `${part.item_code} · ${description} · ${money}` : `${part.item_code} · ${money}`;
}

function CostsCells({ costs }: Readonly<{ costs: PackageCosts }>) {
  return (
    <>
      <td className={CELL}>{formatMoney(costs.contracted, costs.currency)}</td>
      <td className={CELL}>
        {formatMoney(costs.forecast, costs.currency)}
        {costs.unbudgeted_cost === null ? null : (
          <span className="block text-xs text-muted-foreground">
            incluye {formatMoney(costs.unbudgeted_cost, costs.currency)} sin partida contratada
          </span>
        )}
      </td>
      <td className={CELL}>{formatMoney(costs.purchased, costs.currency)}</td>
      <td className={CELL}>{formatSignedMoney(costs.variance_vs_forecast, costs.currency)}</td>
      <td className={CELL}>{formatSignedMoney(costs.margin_vs_contracted, costs.currency)}</td>
    </>
  );
}

function CostsHeader() {
  return (
    <thead>
      <tr>
        <th className="px-3 py-2 text-left text-xs font-medium uppercase tracking-wide text-muted-foreground">
          {""}
        </th>
        <th className={HEAD}>Contratado</th>
        <th className={HEAD}>Coste previsto</th>
        <th className={HEAD}>Comprado</th>
        <th className={HEAD}>Desviación vs previsto</th>
        <th className={HEAD}>Margen vs contratado</th>
      </tr>
    </thead>
  );
}

export function ProcurementCostsTable({
  packages,
  nodes,
}: Readonly<{
  packages: CostsByPackage[];
  nodes: CostsByNode[];
}>) {
  return (
    <section className="space-y-6" aria-labelledby="procurement-costs-title">
      <h2 id="procurement-costs-title" className="text-lg font-semibold">
        Importes por paquete y por nodo de la WBS
      </h2>
      <div className="overflow-x-auto rounded-md border">
        <table className="w-full text-sm">
          <caption className="sr-only">Importes de los paquetes de compra</caption>
          <CostsHeader />
          <tbody>
            {packages.map((row) => (
              <tr key={row.package_id} className="border-t">
                <th scope="row" className="px-3 py-2 text-left font-medium">
                  {row.reference}
                </th>
                <CostsCells costs={row.costs} />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="overflow-x-auto rounded-md border">
        <table className="w-full text-sm">
          <caption className="sr-only">Importes acumulados por nodo de la WBS aprobada</caption>
          <CostsHeader />
          <tbody>
            {nodes.map((row) => (
              <tr key={row.node_id} className="border-t">
                <th scope="row" className="px-3 py-2 text-left font-medium">
                  {row.label}
                </th>
                <CostsCells costs={row.costs} />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

type AmountFormProps = {
  ids: string;
  amount: string;
  currency: string;
  pending: boolean;
  onAmountChange: (value: string) => void;
  onCurrencyChange: (value: string) => void;
  onSubmit: (event: FormEvent) => void;
};

/** El formulario del importe comprado y su moneda: sin moneda no se guarda un importe. */
function AmountForm({
  ids,
  amount,
  currency,
  pending,
  onAmountChange,
  onCurrencyChange,
  onSubmit,
}: Readonly<AmountFormProps>) {
  return (
    <form className="flex flex-wrap items-end gap-3" onSubmit={onSubmit}>
      <div className="space-y-1">
        <label className="text-sm font-medium" htmlFor={`${ids}-amount`}>
          Importe comprado
        </label>
        <input
          id={`${ids}-amount`}
          className={CONTROL}
          inputMode="decimal"
          value={amount}
          onChange={(event) => onAmountChange(event.target.value)}
        />
      </div>
      <div className="space-y-1">
        <label className="text-sm font-medium" htmlFor={`${ids}-currency`}>
          Moneda
        </label>
        <input
          id={`${ids}-currency`}
          className={CONTROL}
          maxLength={3}
          value={currency}
          onChange={(event) => onCurrencyChange(event.target.value.toUpperCase())}
        />
      </div>
      <Button type="submit" disabled={pending || currency.trim() === ""}>
        Guardar importe
      </Button>
      {currency.trim() === "" ? (
        <p className="text-sm text-muted-foreground">
          Sin moneda no se guarda un importe: la lectura no la supone, así que la escritura la pide.
        </p>
      ) : null}
    </form>
  );
}

type LinkCostLineFormProps = {
  ids: string;
  itemCode: string;
  parentCode: string;
  pending: boolean;
  contractedParts: ContractedPartOption[] | null;
  contractedPartsError: boolean;
  packageContractedParts: string[] | null;
  parentNotInPackage: boolean;
  onItemCodeChange: (value: string) => void;
  onParentCodeChange: (value: string) => void;
  onSubmit: (event: FormEvent) => void;
  onLinkContractedPart?: (itemCode: string) => void;
  onUnlinkContractedPart?: (itemCode: string) => void;
};

/** El formulario que cuelga una línea de coste de una partida contratada del paquete. */
function LinkCostLineForm({
  ids,
  itemCode,
  parentCode,
  pending,
  contractedParts,
  contractedPartsError,
  packageContractedParts,
  parentNotInPackage,
  onItemCodeChange,
  onParentCodeChange,
  onSubmit,
  onLinkContractedPart,
  onUnlinkContractedPart,
}: Readonly<LinkCostLineFormProps>) {
  return (
    <form className="flex flex-wrap items-end gap-3" onSubmit={onSubmit}>
      <div className="space-y-1">
        <label className="text-sm font-medium" htmlFor={`${ids}-item`}>
          Código de la línea de coste
        </label>
        <input
          id={`${ids}-item`}
          className={CONTROL}
          value={itemCode}
          onChange={(event) => onItemCodeChange(event.target.value)}
        />
      </div>
      <div className="space-y-1">
        <label className="text-sm font-medium" htmlFor={`${ids}-parent`}>
          Partida contratada
        </label>
        {contractedPartsError ? (
          // Sin la lista no se inventa un selector vacío: se escribe el código y el servidor
          // comprueba que exista y que sea una partida contratada.
          <input
            id={`${ids}-parent`}
            className={CONTROL}
            value={parentCode}
            onChange={(event) => onParentCodeChange(event.target.value)}
          />
        ) : (
          <select
            id={`${ids}-parent`}
            className={CONTROL}
            value={parentCode}
            disabled={contractedParts === null}
            onChange={(event) => onParentCodeChange(event.target.value)}
          >
            {contractedParts === null ? (
              <option value="">Cargando partidas…</option>
            ) : (
              <>
                <option value="">Sin partida contratada</option>
                {contractedParts.map((part) => (
                  <option key={part.item_code} value={part.item_code}>
                    {contractedPartLabel(part)}
                  </option>
                ))}
              </>
            )}
          </select>
        )}
      </div>
      {packageContractedParts !== null && onLinkContractedPart && onUnlinkContractedPart ? (
        // La partida elegida se enlaza o se quita del paquete por su ruta: el selector no
        // supone nada sobre lo que ya cuelga del paquete.
        packageContractedParts.includes(parentCode) ? (
          <Button
            type="button"
            variant="outline"
            disabled={pending || parentCode === ""}
            onClick={() => onUnlinkContractedPart(parentCode)}
          >
            Quitar del paquete
          </Button>
        ) : (
          <Button
            type="button"
            variant="outline"
            disabled={pending || parentCode === ""}
            onClick={() => onLinkContractedPart(parentCode)}
          >
            Añadir al paquete
          </Button>
        )
      ) : null}
      <Button type="submit" disabled={pending || itemCode.trim() === "" || parentNotInPackage}>
        Enlazar línea
      </Button>
      {parentNotInPackage ? (
        <output className="text-sm text-muted-foreground">
          Esa partida no está enlazada a este paquete: añádela antes de colgar la línea de ella.
        </output>
      ) : null}
    </form>
  );
}

export function PackageCostsEditor({
  reference,
  costs,
  pending = false,
  failed = false,
  onSaveAmount,
  onLinkCostLine,
  onUnlinkCostLine,
  canEdit = true,
  linesError = false,
  contractedParts = null,
  contractedPartsError = false,
  packageContractedParts = null,
  onLinkContractedPart,
  onUnlinkContractedPart,
}: Readonly<{
  reference: string;
  costs: PackageCosts;
  pending?: boolean;
  failed?: boolean;
  onSaveAmount: (amount: Money | null, currency: string) => void;
  onLinkCostLine: (itemCode: string, parentItemCode: string | null) => void;
  onUnlinkCostLine: (itemCode: string) => void;
  /** Sin permiso de edición no se pintan los formularios ni el botón de desenlazar. */
  canEdit?: boolean;
  /** La lectura de las líneas del paquete falló: se dice, no se pinta una lista vacía. */
  linesError?: boolean;
  /** Las partidas contratadas del proyecto; `null` es que aún no han llegado. */
  contractedParts?: ContractedPartOption[] | null;
  /** La lectura de las partidas falló: se escribe el código a mano, no se pinta un selector vacío. */
  contractedPartsError?: boolean;
  /** Códigos de las partidas que ya cuelgan de este paquete; `null` es que aún no han llegado. */
  packageContractedParts?: string[] | null;
  /** Enlaza la partida elegida al paquete. Sin esto no se pinta el botón. */
  onLinkContractedPart?: (itemCode: string) => void;
  /** Quita del paquete la partida elegida. */
  onUnlinkContractedPart?: (itemCode: string) => void;
}>) {
  const ids = useId();
  const [amount, setAmount] = useState(costs.purchased ?? "");
  const [currency, setCurrency] = useState(costs.currency);
  const [itemCode, setItemCode] = useState("");
  const [parentCode, setParentCode] = useState("");

  function saveAmount(event: FormEvent) {
    event.preventDefault();
    // Se acepta la coma decimal (1250,50): el servidor espera punto.
    onSaveAmount(amount.trim() === "" ? null : amount.trim().replace(",", "."), currency);
  }

  // Una partida del proyecto que no cuelga del paquete no puede ser padre: el enlace responde 422.
  // Se avisa antes y no se deja enviar, en vez de dejar que falle y hablar de «revisa el importe».
  const parentNotInPackage =
    parentCode !== "" && packageContractedParts !== null && !packageContractedParts.includes(parentCode);

  function linkLine(event: FormEvent) {
    event.preventDefault();
    if (parentNotInPackage) return;
    onLinkCostLine(itemCode.trim(), parentCode.trim() === "" ? null : parentCode.trim());
  }

  return (
    <section className="space-y-4" aria-labelledby={`${ids}-title`}>
      <header className="space-y-1">
        <h3 id={`${ids}-title`} className="text-base font-semibold">
          Importes del paquete {reference}
        </h3>
        <p className="text-sm text-muted-foreground">
          Contratado {formatMoney(costs.contracted, costs.currency)} · previsto{" "}
          {formatMoney(costs.forecast, costs.currency)} · comprado{" "}
          {formatMoney(costs.purchased, costs.currency)} · desviación{" "}
          {formatSignedMoney(costs.variance_vs_forecast, costs.currency)} · margen{" "}
          {formatSignedMoney(costs.margin_vs_contracted, costs.currency)}
        </p>
        {costs.unbudgeted_cost === null ? null : (
          <p className="text-sm text-muted-foreground">
            Dentro del previsto, {formatMoney(costs.unbudgeted_cost, costs.currency)} de coste sin
            partida contratada.
          </p>
        )}
      </header>

      {canEdit ? (
        <AmountForm
          ids={ids}
          amount={amount}
          currency={currency}
          pending={pending}
          onAmountChange={setAmount}
          onCurrencyChange={(value) => setCurrency(value.toUpperCase())}
          onSubmit={saveAmount}
        />
      ) : null}

      {canEdit ? (
        <LinkCostLineForm
          ids={ids}
          itemCode={itemCode}
          parentCode={parentCode}
          pending={pending}
          contractedParts={contractedParts}
          contractedPartsError={contractedPartsError}
          packageContractedParts={packageContractedParts}
          parentNotInPackage={parentNotInPackage}
          onItemCodeChange={setItemCode}
          onParentCodeChange={setParentCode}
          onSubmit={linkLine}
          onLinkContractedPart={onLinkContractedPart}
          onUnlinkContractedPart={onUnlinkContractedPart}
        />
      ) : null}

      {contractedPartsError ? (
        <p role="alert" className="text-sm text-destructive">
          No se pudieron leer las partidas contratadas del proyecto: escribe el código de la partida.
        </p>
      ) : null}

      {contractedParts !== null && contractedParts.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          El presupuesto contratado de este proyecto no tiene partidas: la línea se guarda sin partida.
        </p>
      ) : null}

      {linesError ? (
        <p role="alert" className="text-sm text-destructive">
          No se pudieron leer las líneas de coste de este paquete. Vuelve a intentarlo.
        </p>
      ) : null}

      {failed ? (
        <p role="alert" className="text-sm text-destructive">
          No se pudo guardar. Revisa el importe y vuelve a intentarlo.
        </p>
      ) : null}

      <ul className="divide-y rounded-md border text-sm">
        {(costs.lines ?? []).map((line) => (
          <li key={line.item_code} className="flex items-center justify-between gap-3 px-3 py-2">
            <span>
              <span className="font-medium">{line.item_code}</span>
              <span className="text-muted-foreground">
                {" "}
                · {line.parent_item_code ?? "sin partida contratada"} ·{" "}
                {formatMoney(line.amount, line.currency ?? null)}
              </span>
            </span>
            {canEdit ? (
              <Button
                type="button"
                variant="outline"
                disabled={pending}
                onClick={() => onUnlinkCostLine(line.item_code)}
              >
                Desenlazar
              </Button>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
