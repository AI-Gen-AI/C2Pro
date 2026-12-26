import Link from "next/link";
import {
  ArrowUpRight,
  CircleAlert,
  FileSpreadsheet,
  GitCompareArrows,
  Wallet,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import type {
  BudgetDeviation,
  BudgetForecastSummary,
  BudgetLineEvidence,
  BudgetMoney,
  BudgetSourceRef,
  BudgetSourceTotal,
} from "@/lib/api/generated/models";

export type BudgetRole = "contracted" | "forecast";

// Keep every significant digit sent by the API, including amounts beyond the
// safe integer range and amounts with up to six decimal places.
export function formatBudgetDecimal(
  raw: string,
  minimumFractionDigits = 2,
): string {
  const value = /^-?0(?:\.0+)?e[-+]?\d+$/i.test(raw) ? "0" : raw;
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
  if (!match) return "No disponible";
  const [, sign, integer, fraction = ""] = match;
  const whole = integer.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  const decimals = fraction
    .replace(/0+$/, "")
    .padEnd(minimumFractionDigits, "0");
  return `${sign && /[1-9]/.test(`${integer}${fraction}`) ? "−" : ""}${whole}${decimals ? `,${decimals}` : ""}`;
}

function moneyText(money: BudgetMoney): string {
  return `${formatBudgetDecimal(money.amount)} ${money.currency}`;
}

function isPositive(value: string): boolean {
  return !value.startsWith("-") && /[1-9]/.test(value.split(/[eE]/)[0]);
}

function signedAmount(value: string): string {
  return `${isPositive(value) ? "+" : ""}${formatBudgetDecimal(value)}`;
}

function revisionHref(projectId: string, source: BudgetSourceRef): string {
  // A budget cell or BC3 code is not a verified S4 evidence-row locator. Link
  // to the specific immutable revision, and show the original locator as text.
  const query = new URLSearchParams({
    documentId: source.document_id,
    revisionId: source.revision_id,
  });
  return `/projects/${encodeURIComponent(projectId)}/evidence?${query}`;
}

function EvidenceLink({
  projectId,
  evidence,
}: {
  projectId: string;
  evidence: BudgetLineEvidence;
}) {
  const location =
    evidence.format === "xlsx" && evidence.sheet && evidence.cell
      ? `${evidence.sheet}!${evidence.cell}`
      : evidence.locator;
  return (
    <Link
      href={revisionHref(projectId, evidence)}
      className="group inline-flex max-w-full items-start gap-1.5 text-xs text-primary-text hover:underline"
      aria-label={`Abrir revisión de ${evidence.file}, ${location}`}
    >
      <FileSpreadsheet
        aria-hidden="true"
        className="mt-0.5 size-3.5 shrink-0"
      />
      <span className="min-w-0 [overflow-wrap:anywhere]">
        {evidence.file}
        <span className="block text-muted-foreground group-hover:text-primary-text">
          {location}
        </span>
      </span>
    </Link>
  );
}

const LABELS: Record<BudgetRole, string> = {
  contracted: "Contratado",
  forecast: "Previsión",
};

function SourceCard({
  projectId,
  role,
  value,
  onChoose,
}: {
  projectId: string;
  role: BudgetRole;
  value: BudgetSourceTotal | null;
  onChoose?: (role: BudgetRole) => void;
}) {
  const Icon = role === "contracted" ? Wallet : FileSpreadsheet;
  const isPartial = value?.is_partial ?? false;
  const exclusions = value?.exclusions ?? [];
  const totals = value?.totals_by_currency ?? [];
  return (
    <section
      aria-label={LABELS[role]}
      className="flex min-w-0 flex-col gap-3 rounded-xl border border-border bg-card p-4 sm:p-5"
    >
      <div className="flex items-center gap-2.5">
        <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-muted text-muted-foreground">
          <Icon className="size-4" aria-hidden="true" />
        </span>
        <h2 className="text-sm font-semibold">{LABELS[role]}</h2>
      </div>
      {isPartial && (
        <p className="text-xs font-semibold text-foreground">Fuente parcial</p>
      )}
      {isPartial && totals.length > 0 && (
        <p className="text-xs font-medium text-muted-foreground">
          Subtotal de las partidas incluidas
        </p>
      )}
      {!value ? (
        <p className="text-base font-semibold">Sin fuente seleccionada</p>
      ) : value.total ? (
        <p className="text-2xl font-semibold tracking-tight tabular-nums [overflow-wrap:anywhere]">
          {moneyText(value.total)}
        </p>
      ) : totals.length === 0 ? (
        <p className="text-base font-semibold">Sin total utilizable</p>
      ) : (
        <ul
          aria-label={`${isPartial ? "Subtotales" : "Totales"} de ${LABELS[role].toLowerCase()} por moneda`}
          className="space-y-1 text-lg font-semibold tabular-nums"
        >
          {totals.map((total) => (
            <li className="[overflow-wrap:anywhere]" key={total.currency}>
              {moneyText(total)}
            </li>
          ))}
        </ul>
      )}
      <div className="mt-auto space-y-1 text-xs text-muted-foreground">
        {value ? (
          <>
            <Link
              className="inline-flex max-w-full items-center gap-1 font-medium text-primary-text hover:underline"
              href={revisionHref(projectId, value.source)}
            >
              <span className="[overflow-wrap:anywhere]">
                {value.source.file}
              </span>
              <ArrowUpRight aria-hidden="true" className="size-3 shrink-0" />
            </Link>
            <p>
              {value.line_count}{" "}
              {value.line_count === 1 ? "partida" : "partidas"}
            </p>
          </>
        ) : (
          <p>
            {role === "contracted"
              ? "Presupuesto base del contrato"
              : "Coste total actualizado"}
          </p>
        )}
        {exclusions.length > 0 && (
          <details className="rounded-md border border-border bg-background p-2.5 text-foreground">
            <summary className="cursor-pointer font-medium">
              {exclusions.length}{" "}
              {exclusions.length === 1 ? "exclusión" : "exclusiones"} en{" "}
              {LABELS[role].toLowerCase()}
            </summary>
            <ul
              aria-label={`Exclusiones de ${LABELS[role].toLowerCase()}`}
              className="mt-2 max-h-56 space-y-2 overflow-y-auto pr-1"
            >
              {exclusions.map((entry) => (
                <li
                  className="border-t border-border pt-2 [overflow-wrap:anywhere]"
                  key={`${entry.scope}:${entry.locator}:${entry.reason}`}
                >
                  <span className="block font-medium">
                    {entry.scope === "sheet"
                      ? `Hoja: ${entry.sheet}`
                      : `${entry.item_code ? `Partida ${entry.item_code} · ` : ""}${entry.locator}`}
                  </span>
                  <span className="text-muted-foreground">
                    {entry.reason_text}
                  </span>
                </li>
              ))}
            </ul>
          </details>
        )}
        {onChoose && (
          <Button
            className="mt-2 h-auto min-h-9 justify-start whitespace-normal px-2.5 py-1.5 text-left text-xs text-foreground"
            variant="outline"
            onClick={() => onChoose(role)}
          >
            {value ? "Cambiar" : "Seleccionar"}{" "}
            {role === "contracted" ? "contratado" : "previsión"}
          </Button>
        )}
      </div>
    </section>
  );
}

function DeviationValue({
  value,
  large = false,
}: {
  value: BudgetDeviation;
  large?: boolean;
}) {
  const size = large ? "text-2xl tracking-tight" : "text-sm";
  return (
    <>
      <p
        className={`font-semibold tabular-nums [overflow-wrap:anywhere] ${size} ${isPositive(value.amount) ? "text-destructive" : "text-foreground"}`}
      >
        {signedAmount(value.amount)} {value.currency}
      </p>
      <p className="text-xs text-muted-foreground">
        {value.percentage === null
          ? "Sin base para calcular el %"
          : `${signedAmount(value.percentage)} %`}
      </p>
    </>
  );
}

function ComparedSide({
  label,
  value,
  evidence,
  projectId,
}: {
  label: string;
  value: BudgetMoney | null;
  evidence: BudgetLineEvidence | null;
  projectId: string;
}) {
  return (
    <div className="min-w-0 space-y-1">
      <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
      <dd className="space-y-1">
        <p className="text-sm font-medium tabular-nums [overflow-wrap:anywhere]">
          {value ? moneyText(value) : "Partida ausente"}
        </p>
        {evidence && <EvidenceLink projectId={projectId} evidence={evidence} />}
      </dd>
    </div>
  );
}

function statusExplanation(data: BudgetForecastSummary): string {
  if (data.reason === "currency_mismatch") {
    const contracted = data.contracted?.totals_by_currency[0]?.currency;
    const forecast = data.forecast?.totals_by_currency[0]?.currency;
    return contracted && forecast
      ? `El contratado está en ${contracted} y la previsión en ${forecast}. No se convierten divisas ni se calcula una desviación. Selecciona fuentes con la misma moneda.`
      : "Las fuentes tienen monedas distintas. No se calcula una desviación.";
  }
  return (
    data.reason_text ??
    "No se pudo calcular una comparación fiable. Revisa las fuentes seleccionadas."
  );
}

export function BudgetForecastView({
  data,
  projectId,
  onChoose,
}: {
  data: BudgetForecastSummary;
  projectId: string;
  onChoose?: (role: BudgetRole) => void;
}) {
  const comparable = data.status === "comparable";
  const label =
    data.status === "partial" ? "Comparación parcial" : "No comparable";
  return (
    <div className="space-y-5">
      {!comparable && (
        <div
          className="flex items-start gap-3 rounded-xl border border-border bg-muted/40 px-4 py-3.5"
          role="status"
        >
          <CircleAlert
            className="mt-0.5 size-4 shrink-0 text-muted-foreground"
            aria-hidden="true"
          />
          <div>
            <h2 className="text-sm font-semibold">{label}</h2>
            <p className="mt-0.5 text-sm text-muted-foreground">
              {statusExplanation(data)}
            </p>
          </div>
        </div>
      )}
      <div className="grid min-w-0 gap-3 md:grid-cols-3">
        <SourceCard
          role="contracted"
          projectId={projectId}
          value={data.contracted}
          onChoose={onChoose}
        />
        <SourceCard
          role="forecast"
          projectId={projectId}
          value={data.forecast}
          onChoose={onChoose}
        />
        <section
          aria-label="Desviación total"
          className="flex min-w-0 flex-col gap-3 rounded-xl border border-border bg-card p-4 sm:p-5"
        >
          <div className="flex items-center gap-2.5">
            <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-muted text-muted-foreground">
              <GitCompareArrows className="size-4" aria-hidden="true" />
            </span>
            <h2 className="text-sm font-semibold">Desviación total</h2>
          </div>
          {comparable && data.deviation ? (
            <div className="space-y-1">
              <DeviationValue value={data.deviation} large />
            </div>
          ) : (
            <p className="text-base font-semibold">No calculada</p>
          )}
          <p className="mt-auto text-xs text-muted-foreground">
            Previsión menos contratado. Una desviación positiva indica
            sobrecoste.
          </p>
        </section>
      </div>
      {comparable && (
        <section
          className="overflow-hidden rounded-xl border border-border bg-card"
          aria-labelledby="budget-variance-heading"
        >
          <header className="space-y-1 border-b border-border p-4 sm:px-5">
            <h2
              id="budget-variance-heading"
              className="text-base font-semibold"
            >
              Partidas con mayor desviación
            </h2>
            <p className="text-sm text-muted-foreground">
              Hasta 10 partidas, ordenadas por la magnitud del cambio.
            </p>
          </header>
          {data.top_deviations.length === 0 ? (
            <p className="px-4 py-5 text-sm text-muted-foreground sm:px-5">
              No hay diferencias por partida entre estas revisiones.
            </p>
          ) : (
            <ol className="divide-y divide-border">
              {data.top_deviations.map((item) => (
                <li
                  key={item.item_code}
                  className="grid min-w-0 gap-3 p-4 sm:px-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)] lg:gap-4"
                >
                  <div className="min-w-0 space-y-0.5">
                    <h3 className="text-sm font-semibold [overflow-wrap:anywhere]">
                      {item.description || item.item_code}
                    </h3>
                    {item.description && (
                      <p className="font-mono text-xs text-muted-foreground [overflow-wrap:anywhere]">
                        {item.item_code}
                      </p>
                    )}
                  </div>
                  <dl className="grid min-w-0 grid-cols-2 gap-3 sm:grid-cols-3">
                    <ComparedSide
                      label="Contratado"
                      value={item.contracted}
                      evidence={item.contracted_evidence}
                      projectId={projectId}
                    />
                    <ComparedSide
                      label="Previsión"
                      value={item.forecast}
                      evidence={item.forecast_evidence}
                      projectId={projectId}
                    />
                    <div className="col-span-2 space-y-1 sm:col-span-1">
                      <dt className="text-xs font-medium text-muted-foreground">
                        Desviación
                      </dt>
                      <dd>
                        <DeviationValue value={item.deviation} />
                      </dd>
                    </div>
                  </dl>
                </li>
              ))}
            </ol>
          )}
        </section>
      )}
    </div>
  );
}
