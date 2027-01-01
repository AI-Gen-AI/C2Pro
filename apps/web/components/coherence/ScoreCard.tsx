'use client';

import { cn } from '@/lib/utils';
import { Card, CardContent } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import {
  Target,
  DollarSign,
  CheckCircle,
  Settings,
  Scale,
  Clock,
  type LucideIcon,
} from 'lucide-react';
import { useCountUp } from '@/hooks/useCountUp';
import { categoryHasEvidence } from '@/lib/coherence/triad-discrepancies';

const CATEGORY_CONFIG: Record<
  string,
  { icon: LucideIcon; color: string; label: string }
> = {
  SCOPE: { icon: Target, color: '#00ACC1', label: 'Alcance' },
  BUDGET: { icon: DollarSign, color: '#6929C4', label: 'Presupuesto' },
  QUALITY: { icon: CheckCircle, color: '#1192E8', label: 'Calidad' },
  TECHNICAL: { icon: Settings, color: '#005D5D', label: 'Técnico' },
  LEGAL: { icon: Scale, color: '#9F1853', label: 'Legal' },
  TIME: { icon: Clock, color: '#FA4D56', label: 'Plazo' },
};

function getSeverity(score: number | null) {
  // ADR-009 \u00A718: null evidence is NOT incoherence. Render neutral "Pending"
  // chip with a non-destructive variant. Red is reserved for validated
  // incoherence only.
  // An exact 0 is the engine's placeholder for a category with no evidence (computed scores are floored above 0).
  if (!categoryHasEvidence(score)) {
    return { label: 'Sin datos suficientes', variant: 'outline' as const, shape: '\u25CB' };
  }
  if (score >= 80) return { label: 'Bien', variant: 'success' as const, shape: '\u25CF' };
  if (score >= 60) return { label: 'Atención', variant: 'warning' as const, shape: '\u25C6' };
  return { label: 'Crítico', variant: 'destructive' as const, shape: '\u25B2' };
}

interface ScoreCardProps {
  category: string;
  score: number | null;
  weight: number;
  /** ADR-009 §18: null means the count is unknown (not yet loaded / failed to
   * load) and must render as absent, never a fabricated zero. */
  alertCount: number | null;
  selected?: boolean;
  onClick?: () => void;
}

export function ScoreCard({
  category,
  score,
  weight,
  alertCount,
  selected,
  onClick,
}: ScoreCardProps) {
  const config = CATEGORY_CONFIG[category] ?? CATEGORY_CONFIG.SCOPE;
  const hasEvidence = categoryHasEvidence(score);
  const severity = getSeverity(score);
  const animated = useCountUp(hasEvidence ? score : null);
  const displayScore = animated === null ? '\u2014' : animated;
  const Icon = config.icon;

  return (
    <Card
      className={cn(
        'cursor-pointer transition-all duration-200 hover:shadow-md',
        'focus-visible:ring-ring focus-visible:ring-2 focus-visible:ring-offset-2',
        selected && 'ring-1',
        !hasEvidence && 'bg-muted/30 text-muted-foreground'
      )}
      style={{
        borderColor: selected ? config.color : undefined,
        backgroundColor: selected ? `${config.color}08` : undefined,
        ...(selected ? { boxShadow: `0 0 0 1px ${config.color}40` } : {}),
      }}
      onClick={onClick}
      tabIndex={0}
      role="button"
      aria-label={`${config.label}: ${!hasEvidence ? 'sin datos suficientes' : `${score}/100`}, ${alertCount === null ? 'número de alertas desconocido' : `${alertCount} ${alertCount === 1 ? 'alerta' : 'alertas'}`}, ${severity.label}`}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onClick?.();
        }
      }}
    >
      <CardContent className="flex items-center gap-3 p-3.5">
        <div
          className="flex h-[38px] w-[38px] shrink-0 items-center justify-center rounded-md"
          style={{ backgroundColor: `${config.color}15` }}
        >
          <Icon
            className="h-[18px] w-[18px]"
            style={{ color: config.color }}
            strokeWidth={1.75}
            aria-hidden
          />
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-1">
            <span className="font-mono text-[22px] font-bold leading-none tabular-nums">
              {displayScore}
            </span>
            <span className="text-[11px] text-muted-foreground">
              {!hasEvidence ? 'sin datos' : '/100'}
            </span>
          </div>
          <div className="flex items-center gap-1 text-xs text-muted-foreground">
            <span>{config.label}</span>
            <span className="text-muted-foreground/50">&middot;</span>
            <span className="font-mono text-[11px]">
              {Math.round(weight * 100)}%
            </span>
          </div>
        </div>

        <Badge
          variant={severity.variant}
          className={cn('shrink-0 gap-1 text-[11px]', !hasEvidence && 'border-transparent bg-muted text-muted-foreground')}
        >
          <span aria-hidden>{severity.shape}</span>
          {severity.label}
        </Badge>

        {alertCount !== null && alertCount > 0 && (
          <span
            className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-destructive/10 font-mono text-[11px] font-semibold text-destructive"
            aria-label={`${alertCount} ${alertCount === 1 ? 'alerta' : 'alertas'}`}
          >
            {alertCount}
          </span>
        )}
      </CardContent>
    </Card>
  );
}
