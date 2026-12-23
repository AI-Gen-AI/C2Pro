/** Test Suite ID: TS-WEB-JV1-T4-HEALTH */
import { ChevronDown } from "lucide-react";

import { Badge, type BadgeProps } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

import { buyerText } from "./health-b10-buyer-text";

const DIMENSIONS = {
  schedule: "Plazo",
  cost: "Coste",
  deliverables: "Entregables",
  contract: "Contrato",
} as const;

type Dimension = keyof typeof DIMENSIONS;
type ScoredBand = "healthy" | "watch" | "at_risk" | "critical";
type UnscoredBand = "no_data" | "not_applicable";
type Detail = { label: string; value: string };
type Action = { href: string; label: string };

type AuditDetails = {
  inputs: readonly Detail[];
  caps: readonly Detail[];
  confidence?: string;
  coverage?: "partial";
};

type DimensionCard = AuditDetails &
  (
    | { score: number; band: ScoredBand; reason?: string }
    | ({ score: null; band: UnscoredBand; reason: string } & (
        | { action: Action; actionUnavailable?: never }
        | { action?: never; actionUnavailable: string }
      ))
  );

/** Presentation model, not a wire type. An adapter must validate source values and label inputs. */
export type B10DimensionCards = Record<Dimension, DimensionCard>;

const BANDS: Record<
  ScoredBand | UnscoredBand,
  { label: string; variant: BadgeProps["variant"]; className?: string }
> = {
  healthy: { label: "Sano", variant: "success" },
  watch: {
    label: "Vigilancia",
    variant: "warning",
    className: "text-amber-900 dark:text-amber-300",
  },
  at_risk: {
    label: "En riesgo",
    variant: "outline",
    className:
      "border-orange-200 bg-orange-50 text-orange-900 dark:border-orange-900 dark:bg-orange-950 dark:text-orange-200",
  },
  critical: { label: "Crítico", variant: "destructive" },
  no_data: { label: "Sin datos", variant: "secondary" },
  not_applicable: { label: "No aplicable", variant: "secondary" },
};

// Do not round a score just below a band boundary up to that boundary.
const formatScore = new Intl.NumberFormat("es-ES", {
  maximumFractionDigits: 2,
  roundingMode: "trunc",
});

function AuditRows({ rows }: { rows: readonly Detail[] }) {
  return (
    <dl className="divide-y">
      {rows.map(({ label, value }, index) => (
        <div
          key={`${index}:${label}`}
          className="grid grid-cols-[minmax(0,3fr)_minmax(0,2fr)] gap-2 py-2"
        >
          <dt className="wrap-anywhere text-muted-foreground">
            {buyerText(label) ?? "Detalle"}
          </dt>
          <dd className="wrap-anywhere text-right font-medium">
            {buyerText(value) ?? "Referencia documental no disponible"}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function ScoreCard({ title, card }: { title: string; card: DimensionCard }) {
  const band = BANDS[card.band];
  const reason = buyerText(card.reason);

  return (
    <Card role="article" aria-label={title} className="min-w-0 space-y-3 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        <Badge variant={band.variant} className={band.className}>
          {band.label}
        </Badge>
      </div>
      {card.score === null ? (
        <>
          <p className="text-lg font-semibold">Sin puntuación</p>
          <p className="text-sm text-muted-foreground">
            {reason ?? "No hay detalle verificable para esta dimensión."}
          </p>
          {card.action ? (
            <a
              href={card.action.href}
              className={buttonVariants({ variant: "outline", size: "sm" })}
            >
              {card.action.label}
            </a>
          ) : (
            <p className="text-xs text-muted-foreground">
              {card.actionUnavailable}
            </p>
          )}
        </>
      ) : (
        <p className="flex items-baseline gap-1.5 tabular-nums">
          <span className="text-3xl font-semibold tracking-tight">
            {formatScore.format(card.score)}
          </span>
          <span className="text-xs text-muted-foreground">/ 100</span>
        </p>
      )}
      {card.coverage === "partial" && (
        <p className="text-sm font-medium">Cobertura parcial</p>
      )}
      {card.confidence && (
        <p className="text-xs text-muted-foreground">
          Confianza en los datos: {card.confidence}
        </p>
      )}
      <details className="group border-t">
        <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-2 text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden">
          ¿Por qué esta puntuación?
          <ChevronDown
            className="size-4 shrink-0 text-muted-foreground group-open:rotate-180"
            aria-hidden="true"
          />
        </summary>
        <div className="space-y-2 pt-1 text-sm">
          {card.score !== null && reason && <p>{reason}</p>}
          <h4 className="font-medium">Datos del cálculo</h4>
          {card.inputs.length > 0 ? (
            <AuditRows rows={card.inputs} />
          ) : (
            <p className="text-muted-foreground">
              Todavía no hay datos comparables para el cálculo.
            </p>
          )}
          {card.caps.length > 0 ? (
            <>
              <h4 className="font-medium">Topes aplicados</h4>
              <AuditRows rows={card.caps} />
            </>
          ) : (
            <p className="text-muted-foreground">
              No se ha aplicado ningún tope.
            </p>
          )}
        </div>
      </details>
    </Card>
  );
}

export function HealthB10Dimensions({
  dimensions,
}: {
  dimensions: B10DimensionCards;
}) {
  return (
    <section aria-label="Dimensiones de salud" className="space-y-3">
      <div>
        <h2 className="text-lg font-semibold">Dimensiones de salud</h2>
        <p className="text-sm text-muted-foreground">
          Detalle por dimensión. La salud global todavía no incluye estas
          puntuaciones.
        </p>
      </div>
      <div className="grid items-start gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {(Object.keys(DIMENSIONS) as Dimension[]).map((dimension) => (
          <ScoreCard
            key={dimension}
            title={DIMENSIONS[dimension]}
            card={dimensions[dimension]}
          />
        ))}
      </div>
    </section>
  );
}
