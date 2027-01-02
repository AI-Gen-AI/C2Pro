'use client';

import { useEffect, useMemo, useState } from 'react';
import { env } from '@/config/env';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Badge } from '@/components/ui/badge';
import { Search, Download, Sparkles } from 'lucide-react';
import { useRaci, type RaciRow } from '@/hooks/useRaci';
import { useProjects } from '@/hooks/useProjects';
import type { ProjectListItem } from '@/lib/api/contracts';

type RaciTemplate = {
  id: string;
  name: string;
  summary: string;
  governanceFocus: string;
  defaultActivities: string[];
  stakeholderTracks: string[];
};

type AutoAssignGoal = 'rebalance' | 'clarify' | 'expedite';

type AutoAssignSuggestion = {
  activity: string;
  rationale: string;
  changes: Partial<RaciRow>;
};

const raciTypes = {
  R: { label: 'Responsable', color: 'bg-blue-100 text-blue-700' },
  A: { label: 'Aprueba', color: 'bg-green-100 text-green-700' },
  C: { label: 'Consultado', color: 'bg-yellow-100 text-yellow-700' },
  I: { label: 'Informado', color: 'bg-gray-100 text-gray-700' },
};

const RACI_TEMPLATES: RaciTemplate[] = [
  {
    id: 'epc-megaproject',
    name: 'Macroproyecto EPC',
    summary: 'Coordina la responsabilidad de ingeniería, compras y construcción de varios paquetes.',
    governanceFocus: 'Entrega integrada de paquetes',
    defaultActivities: ['Adjudicación del paquete', 'Cierre de diseño', 'Coordinación en obra'],
    stakeholderTracks: ['Comité comercial', 'PMO de entrega', 'Dirección del contratista'],
  },
  {
    id: 'industrial-retrofit',
    name: 'Reforma industrial',
    summary: 'Equilibra la planificación de paradas, los controles de seguridad y la responsabilidad de la ejecución por fases.',
    governanceFocus: 'Preparación y ejecución de la parada',
    defaultActivities: ['Planificación de la parada', 'Revisión de aislamientos', 'Hito de puesta en marcha'],
    stakeholderTracks: ['Operación de planta', 'Responsable de mantenimiento', 'Célula de seguridad'],
  },
  {
    id: 'public-infrastructure',
    name: 'Infraestructura pública',
    summary: 'Despliega un modelo RACI preparado para gobernar programas de entrega regulados.',
    governanceFocus: 'Aprobaciones públicas y trazabilidad de los interesados',
    defaultActivities: ['Control de permisos', 'Revisión de financiación', 'Revisión comunitaria'],
    stakeholderTracks: ['Representante del propietario', 'Asuntos regulatorios', 'Enlace con la comunidad'],
  },
];

function formatTimelineDate(value?: string | null): string {
  if (!value) {
    return 'Sin fecha';
  }

  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return 'Sin fecha';
  }

  const year = date.getUTCFullYear();
  const month = String(date.getUTCMonth() + 1).padStart(2, '0');
  const day = String(date.getUTCDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function buildTimelineRows(
  rows: ReturnType<typeof useRaci>['data'],
): Array<{
  activity: string;
  phaseLabel: string;
  scheduleLabel: string;
  offset: number;
  width: number;
}> {
  if (rows.length === 0) {
    return [];
  }

  const normalized = rows.map((row, index) => ({
    activity: row.activity,
    sequenceIndex: row.sequenceIndex ?? index + 1,
    taskCode: row.taskCode ?? `T-${index + 1}`,
    plannedStart: row.plannedStart ?? null,
    plannedEnd: row.plannedEnd ?? null,
  }));

  const datedRows = normalized.filter((row) => row.plannedStart && row.plannedEnd);
  const anchorMs =
    datedRows.length > 0
      ? Math.min(...datedRows.map((row) => new Date(row.plannedStart as string).getTime()))
      : null;
  const maxEndMs =
    datedRows.length > 0
      ? Math.max(...datedRows.map((row) => new Date(row.plannedEnd as string).getTime()))
      : null;
  const totalDurationMs =
    anchorMs !== null && maxEndMs !== null ? Math.max(maxEndMs - anchorMs, 24 * 60 * 60 * 1000) : null;

  return normalized.map((row, index) => {
    const startMs = row.plannedStart ? new Date(row.plannedStart).getTime() : null;
    const endMs = row.plannedEnd ? new Date(row.plannedEnd).getTime() : null;
    const hasSchedule =
      startMs !== null &&
      endMs !== null &&
      !Number.isNaN(startMs) &&
      !Number.isNaN(endMs) &&
      anchorMs !== null &&
      totalDurationMs !== null;

    const offset = hasSchedule ? ((startMs - anchorMs) / totalDurationMs) * 100 : index * 18;
    const width = hasSchedule
      ? Math.max(((endMs - startMs) / totalDurationMs) * 100, 12)
      : 32 + (index % 3) * 12;

    return {
      activity: row.activity,
      phaseLabel: `Secuencia ${row.sequenceIndex} · ${row.taskCode}`,
      scheduleLabel: `${formatTimelineDate(row.plannedStart)} a ${formatTimelineDate(row.plannedEnd)}`,
      offset,
      width,
    };
  });
}

function areRaciRowsEqual(left: RaciRow[], right: RaciRow[]): boolean {
  if (left.length !== right.length) {
    return false;
  }

  return left.every((row, index) => {
    const candidate = right[index];
    return (
      row.activity === candidate?.activity &&
      row.projectManager === candidate?.projectManager &&
      row.technicalLead === candidate?.technicalLead &&
      row.stakeholder === candidate?.stakeholder &&
      row.contractor === candidate?.contractor &&
      row.sequenceIndex === candidate?.sequenceIndex &&
      row.taskCode === candidate?.taskCode &&
      row.plannedStart === candidate?.plannedStart &&
      row.plannedEnd === candidate?.plannedEnd &&
      row.projectId === candidate?.projectId
    );
  });
}

function getFieldLabel(field: keyof Pick<RaciRow, 'projectManager' | 'technicalLead' | 'stakeholder' | 'contractor'>): string {
  switch (field) {
    case 'projectManager':
      return 'Jefe de proyecto';
    case 'technicalLead':
      return 'Responsable técnico';
    case 'stakeholder':
      return 'Interesado';
    case 'contractor':
      return 'Contratista';
  }
}

function buildAutoAssignSuggestions(
  rows: RaciRow[],
  goal: AutoAssignGoal,
  busiestLane: string,
): AutoAssignSuggestion[] {
  const overloadedField =
    busiestLane === 'Jefe de proyecto'
      ? 'projectManager'
      : busiestLane === 'Responsable técnico'
        ? 'technicalLead'
        : busiestLane === 'Interesado'
          ? 'stakeholder'
          : busiestLane === 'Contratista'
            ? 'contractor'
            : null;

  if (!overloadedField) {
    return [];
  }

  const alternatives: Array<keyof Pick<RaciRow, 'projectManager' | 'technicalLead' | 'stakeholder' | 'contractor'>> =
    ['projectManager', 'technicalLead', 'stakeholder', 'contractor'].filter(
      (field) => field !== overloadedField,
    ) as Array<keyof Pick<RaciRow, 'projectManager' | 'technicalLead' | 'stakeholder' | 'contractor'>>;

  return rows.flatMap((row) => {
    const currentValue = row[overloadedField];

    if (goal === 'clarify') {
      const hasAccountable = [row.projectManager, row.technicalLead, row.stakeholder, row.contractor].includes('A');
      if (!hasAccountable) {
        return [
          {
            activity: row.activity,
            rationale: `Añade un único responsable que apruebe en ${row.activity} para una gobernanza de aprobaciones más clara.`,
            changes: { projectManager: 'A' },
          },
        ];
      }

      return [];
    }

    if (goal === 'expedite') {
      if (row.contractor === '' || row.contractor === 'I') {
        return [
          {
            activity: row.activity,
            rationale: `Da al contratista la responsabilidad de ejecución en ${row.activity} para reducir el retraso en los traspasos.`,
            changes: {
              contractor: 'R',
              stakeholder: row.stakeholder === 'R' ? 'C' : row.stakeholder || 'C',
            },
          },
        ];
      }

      return [];
    }

    if (currentValue !== 'A' && currentValue !== 'R') {
      return [];
    }

    const targetField = alternatives.find((field) => row[field] === '' || row[field] === 'I' || row[field] === 'C');
    if (!targetField) {
      return [];
    }

    const reassignedRole = currentValue;
    const retainedRole = currentValue === 'A' ? 'C' : 'I';

    return [
      {
        activity: row.activity,
        rationale: `Traslada la responsabilidad ${currentValue === 'A' ? 'de aprobación' : 'de ejecución'} de ${row.activity} de ${getFieldLabel(overloadedField)} a ${getFieldLabel(targetField)} para reequilibrar el carril más cargado.`,
        changes: {
          [overloadedField]: retainedRole,
          [targetField]: reassignedRole,
        },
      },
    ];
  });
}

export default function RaciPage() {
  const [projectFilter, setProjectFilter] = useState('all');
  const [viewMode, setViewMode] = useState<'matrix' | 'list' | 'timeline'>('matrix');
  const { data: raciData, loading, error } = useRaci(
    projectFilter === 'all' ? undefined : projectFilter,
  );
  const { data: projects } = useProjects(true);
  const [searchQuery, setSearchQuery] = useState('');
  const [templateDialogOpen, setTemplateDialogOpen] = useState(false);
  const [selectedTemplateId, setSelectedTemplateId] = useState(RACI_TEMPLATES[0]?.id ?? '');
  const [autoAssignDialogOpen, setAutoAssignDialogOpen] = useState(false);
  const [autoAssignGoal, setAutoAssignGoal] = useState<AutoAssignGoal>('rebalance');
  const [autoAssignSuggestions, setAutoAssignSuggestions] = useState<AutoAssignSuggestion[]>([]);
  const [raciRows, setRaciRows] = useState<RaciRow[]>([]);
  const [autoAssignSummary, setAutoAssignSummary] = useState<string | null>(null);

  useEffect(() => {
    setRaciRows((currentRows) =>
      areRaciRowsEqual(currentRows, raciData) ? currentRows : raciData,
    );
  }, [raciData]);

  const filteredData = raciRows.filter((row) =>
    row.activity.toLowerCase().includes(searchQuery.toLowerCase())
  );
  const workloadAnalysis = useMemo(() => {
    const stakeholderColumns = [
      { key: 'projectManager', label: 'Jefe de proyecto' },
      { key: 'technicalLead', label: 'Responsable técnico' },
      { key: 'stakeholder', label: 'Interesado' },
      { key: 'contractor', label: 'Contratista' },
    ] as const;
    const loadWeights: Record<string, number> = {
      A: 4,
      R: 3,
      C: 1,
      I: 1,
    };

    const rows = filteredData.map((row) => ({
      activity: row.activity,
      projectManager: row.projectManager,
      technicalLead: row.technicalLead,
      stakeholder: row.stakeholder,
      contractor: row.contractor,
    }));

    const metrics = stakeholderColumns.map(({ key, label }) => {
      let assignments = 0;
      let load = 0;

      rows.forEach((row) => {
        const role = String(row[key] ?? '').trim();
        if (!role) {
          return;
        }

        assignments += 1;
        load += loadWeights[role] ?? 0;
      });

      return { label, assignments, load };
    });

    const busiestLane = [...metrics].sort((left, right) => right.load - left.load)[0];

    return {
      metrics,
      busiestLane: busiestLane?.label ?? 'Sin carga activa',
    };
  }, [filteredData]);
  const overloadConflicts = useMemo(() => {
    const overloaded = workloadAnalysis.metrics.filter((metric) => metric.load >= 9);

    return {
      overloaded,
      summary:
        overloaded.length === 1
          ? '1 carril de interesado sobrecargado'
          : `${overloaded.length} carriles de interesado sobrecargados`,
      recommendation:
        overloaded.length > 0
          ? `Centra el siguiente reequilibrio en las asignaciones de ${overloaded[0]?.label ?? 'una persona sobrecargada'}.`
          : 'No hay ningún carril de interesado sobrecargado en el ámbito actual.',
    };
  }, [workloadAnalysis.metrics]);
  const timelineRows = useMemo(() => buildTimelineRows(filteredData), [filteredData]);

  if (!env.FEATURE_RACI_GENERATION) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold tracking-tight">Matriz RACI</h1>
        <div className="rounded-2xl border border-border/70 bg-muted/20 p-6 text-sm text-muted-foreground">
          La generación de la RACI todavía no está activada en este entorno.
        </div>
      </div>
    );
  }

  if (loading) {
    return (
      <div className="flex items-center justify-center py-24 text-muted-foreground">
        Cargando la matriz RACI…
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex items-center justify-center py-24 text-destructive">
        {error.message}
      </div>
    );
  }

  const selectedTemplate =
    RACI_TEMPLATES.find((template) => template.id === selectedTemplateId) ??
    RACI_TEMPLATES[0];

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">Matriz RACI</h1>
          <p className="text-muted-foreground">
            Define quién responde, aprueba, consulta y es informado en cada actividad
          </p>
          {autoAssignSummary ? (
            <p className="mt-2 text-sm text-muted-foreground">{autoAssignSummary}</p>
          ) : null}
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => setTemplateDialogOpen(true)}>
            Plantillas RACI
          </Button>
          <Button variant="outline" onClick={() => setAutoAssignDialogOpen(true)}>
            <Sparkles className="mr-2 h-4 w-4" />
            Asignación automática con IA
          </Button>
          <Button variant="outline">
            <Download className="mr-2 h-4 w-4" />
            Exportar
          </Button>
          <Button>
            + Añadir actividad
          </Button>
        </div>
      </div>

      {/* Filters */}
      <div className="flex items-center gap-4">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            placeholder="Buscar actividades..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="pl-9"
          />
        </div>
        <Select value={projectFilter} onValueChange={setProjectFilter}>
          <SelectTrigger className="w-[200px]">
            <SelectValue placeholder="Todos los proyectos" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Todos los proyectos</SelectItem>
            {(projects ?? []).map((project: ProjectListItem) => (
              <SelectItem key={project.id} value={project.id}>
                {project.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant={viewMode === 'matrix' ? 'default' : 'outline'}
            onClick={() => setViewMode('matrix')}
          >
            Vista de matriz
          </Button>
          <Button
            type="button"
            variant={viewMode === 'list' ? 'default' : 'outline'}
            onClick={() => setViewMode('list')}
          >
            Vista de lista
          </Button>
          <Button
            type="button"
            variant={viewMode === 'timeline' ? 'default' : 'outline'}
            onClick={() => setViewMode('timeline')}
          >
            Vista de cronograma
          </Button>
        </div>
      </div>

      {/* Legend */}
      <div className="flex items-center gap-4 rounded-lg border bg-card p-4">
        <span className="text-sm font-medium">Leyenda:</span>
        {Object.entries(raciTypes).map(([key, { label, color }]) => (
          <div key={key} className="flex items-center gap-2">
            <Badge className={color}>{key}</Badge>
            <span className="text-sm text-muted-foreground">{label}</span>
          </div>
        ))}
      </div>

      <section className="rounded-lg border bg-card p-4">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold tracking-tight">Análisis de carga</h2>
            <p className="text-sm text-muted-foreground">
              Carril más cargado: {workloadAnalysis.busiestLane}
            </p>
          </div>
          <Badge variant="outline">{filteredData.length} actividades en el ámbito</Badge>
        </div>

        <div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          {workloadAnalysis.metrics.map((metric) => (
            <div key={metric.label} className="rounded-lg border bg-muted/20 p-4">
              <div className="text-sm font-semibold text-foreground">{metric.label}</div>
              <div className="mt-2 text-sm text-muted-foreground">
                {metric.assignments} asignaciones · carga {metric.load}
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="rounded-lg border bg-card p-4">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold tracking-tight">Detección de conflictos</h2>
            <p className="text-sm text-muted-foreground">{overloadConflicts.summary}</p>
          </div>
          <Badge variant={overloadConflicts.overloaded.length > 0 ? 'destructive' : 'outline'}>
            {overloadConflicts.overloaded.length > 0 ? 'Necesita reequilibrio' : 'Equilibrado'}
          </Badge>
        </div>

        <div className="mt-4 space-y-3">
          {overloadConflicts.overloaded.length > 0 ? (
            <>
              {overloadConflicts.overloaded.map((metric) => (
                <div key={metric.label} className="rounded-lg border bg-red-50/60 p-4">
                  <div className="text-sm font-semibold text-red-900">{metric.label}</div>
                  <div className="mt-1 text-sm text-red-800">
                    {metric.label} supera el umbral de carga segura con una carga de {metric.load}.
                  </div>
                </div>
              ))}
              <p className="text-sm text-muted-foreground">
                {overloadConflicts.recommendation}
              </p>
            </>
          ) : (
            <p className="text-sm text-muted-foreground">
              {overloadConflicts.recommendation}
            </p>
          )}
        </div>
      </section>

      {viewMode === 'timeline' ? (
        <section className="rounded-lg border bg-card p-4">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold tracking-tight">Vista de cronograma (Gantt)</h2>
              <p className="text-sm text-muted-foreground">
                Carriles de actividad secuenciados con las fechas del cronograma de la API y el orden de las tareas.
              </p>
            </div>
            <Badge variant="outline">{timelineRows.length} carriles de cronograma</Badge>
          </div>

          <div className="mt-4 space-y-3">
            {timelineRows.map((row) => (
              <div key={row.activity} className="grid gap-2 md:grid-cols-[220px_1fr] md:items-center">
                <div>
                  <div className="font-medium text-foreground">{row.activity}</div>
                  <div className="text-sm text-muted-foreground">{row.phaseLabel}</div>
                  <div className="text-xs text-muted-foreground">{row.scheduleLabel}</div>
                </div>
                <div className="relative h-10 rounded-full bg-muted/50">
                  <div
                    className="absolute top-2 h-6 rounded-full bg-slate-900"
                    style={{
                      left: `${row.offset}%`,
                      width: `${Math.min(row.width, 90 - row.offset)}%`,
                    }}
                  />
                </div>
              </div>
            ))}
          </div>
        </section>
      ) : viewMode === 'list' ? (
        <section className="rounded-lg border bg-card p-4">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold tracking-tight">Vista de lista para móvil</h2>
              <p className="text-sm text-muted-foreground">
                Tarjetas de actividad pensadas para revisarlas en una pantalla estrecha.
              </p>
            </div>
            <Badge variant="outline">{filteredData.length} tarjetas de actividad</Badge>
          </div>

          <div className="mt-4 space-y-3">
            {filteredData.map((row, index) => (
              <div key={`${row.activity}-${index}`} className="rounded-lg border bg-muted/20 p-4">
                <div className="font-semibold text-foreground">{row.activity}</div>
                <div className="mt-3 grid gap-2 sm:grid-cols-2">
                  <div className="text-sm text-muted-foreground">
                    Jefe de proyecto · {row.projectManager || '-'}
                  </div>
                  <div className="text-sm text-muted-foreground">
                    Responsable técnico · {row.technicalLead || '-'}
                  </div>
                  <div className="text-sm text-muted-foreground">
                    Interesado · {row.stakeholder || '-'}
                  </div>
                  <div className="text-sm text-muted-foreground">
                    Contratista · {row.contractor || '-'}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </section>
      ) : (
        <div className="rounded-lg border bg-card">
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead className="border-b bg-muted/50">
                <tr>
                  <th className="px-4 py-3 text-left text-sm font-medium">
                    Actividad
                  </th>
                  <th className="px-4 py-3 text-center text-sm font-medium">
                    Jefe de proyecto
                  </th>
                  <th className="px-4 py-3 text-center text-sm font-medium">
                    Responsable técnico
                  </th>
                  <th className="px-4 py-3 text-center text-sm font-medium">
                    Interesado
                  </th>
                  <th className="px-4 py-3 text-center text-sm font-medium">
                    Contratista
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {filteredData.map((row, index) => (
                  <tr key={index} className="hover:bg-muted/50 transition-colors">
                    <td className="px-4 py-3 font-medium">{row.activity}</td>
                    <td className="px-4 py-3 text-center">
                      <Badge
                        className={
                          raciTypes[row.projectManager as keyof typeof raciTypes]
                            ?.color
                        }
                      >
                        {row.projectManager}
                      </Badge>
                    </td>
                    <td className="px-4 py-3 text-center">
                      <Badge
                        className={
                          raciTypes[row.technicalLead as keyof typeof raciTypes]
                            ?.color
                        }
                      >
                        {row.technicalLead}
                      </Badge>
                    </td>
                    <td className="px-4 py-3 text-center">
                      <Badge
                        className={
                          raciTypes[row.stakeholder as keyof typeof raciTypes]
                            ?.color
                        }
                      >
                        {row.stakeholder}
                      </Badge>
                    </td>
                    <td className="px-4 py-3 text-center">
                      <Badge
                        className={
                          raciTypes[row.contractor as keyof typeof raciTypes]?.color
                        }
                      >
                        {row.contractor}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <Dialog open={templateDialogOpen} onOpenChange={setTemplateDialogOpen}>
        <DialogContent className="sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle>Plantillas RACI</DialogTitle>
            <DialogDescription>
              Parte de una plantilla de responsabilidades por tipo de proyecto
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-4 md:grid-cols-[1.05fr_1.45fr]">
            <div className="space-y-2">
              {RACI_TEMPLATES.map((template) => {
                const isActive = template.id === selectedTemplate?.id;
                return (
                  <button
                    key={template.id}
                    type="button"
                    onClick={() => setSelectedTemplateId(template.id)}
                    className={`w-full rounded-lg border p-4 text-left transition-colors ${
                      isActive
                        ? 'border-slate-900 bg-slate-950 text-white'
                        : 'border-border bg-background hover:bg-muted/70'
                    }`}
                  >
                    <div className="text-sm font-semibold">{template.name}</div>
                    <div
                      className={`mt-2 text-xs ${
                        isActive ? 'text-slate-200' : 'text-muted-foreground'
                      }`}
                    >
                      {template.governanceFocus}
                    </div>
                  </button>
                );
              })}
            </div>

            {selectedTemplate ? (
              <section className="rounded-xl border bg-muted/30 p-5">
                <h2 className="text-lg font-semibold tracking-tight">
                  {selectedTemplate.name}
                </h2>
                <p className="mt-2 text-sm text-muted-foreground">
                  {selectedTemplate.summary}
                </p>

                <div className="mt-5 grid gap-4 sm:grid-cols-2">
                  <div>
                    <div className="text-xs font-semibold uppercase tracking-[0.18em] text-muted-foreground">
                      Enfoque de gobierno
                    </div>
                    <div className="mt-2 text-sm font-medium">
                      {selectedTemplate.governanceFocus}
                    </div>
                  </div>
                  <div>
                    <div className="text-xs font-semibold uppercase tracking-[0.18em] text-muted-foreground">
                      Carriles de interesados
                    </div>
                    <div className="mt-2 flex flex-wrap gap-2">
                      {selectedTemplate.stakeholderTracks.map((track) => (
                        <Badge key={track} variant="secondary">
                          {track}
                        </Badge>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="mt-5">
                  <div className="text-xs font-semibold uppercase tracking-[0.18em] text-muted-foreground">
                    Actividades por defecto
                  </div>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {selectedTemplate.defaultActivities.map((activity) => (
                      <Badge key={activity} variant="outline">
                        {activity}
                      </Badge>
                    ))}
                  </div>
                </div>
              </section>
            ) : null}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setTemplateDialogOpen(false)}>
              Cerrar
            </Button>
            <Button onClick={() => setTemplateDialogOpen(false)}>
              Usar plantilla
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={autoAssignDialogOpen}
        onOpenChange={(open) => {
          setAutoAssignDialogOpen(open);
          if (!open) {
            setAutoAssignSuggestions([]);
          }
        }}
      >
        <DialogContent className="sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle>Asignación automática con IA</DialogTitle>
            <DialogDescription>
              Genera propuestas de responsabilidad según la carga, a partir de la matriz RACI vigente.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-5">
            <div className="grid gap-4 md:grid-cols-3">
              <div className="rounded-lg border bg-muted/30 p-4">
                <div className="text-xs font-semibold uppercase tracking-[0.18em] text-muted-foreground">
                  Actividades en el ámbito
                </div>
                <div className="mt-2 text-2xl font-semibold">{filteredData.length}</div>
              </div>
              <div className="rounded-lg border bg-muted/30 p-4">
                <div className="text-xs font-semibold uppercase tracking-[0.18em] text-muted-foreground">
                  Carril más cargado
                </div>
                <div className="mt-2 text-lg font-semibold">{workloadAnalysis.busiestLane}</div>
              </div>
              <div className="rounded-lg border bg-muted/30 p-4">
                <div className="text-xs font-semibold uppercase tracking-[0.18em] text-muted-foreground">
                  Estado de conflictos
                </div>
                <div className="mt-2 text-sm font-medium">{overloadConflicts.summary}</div>
              </div>
            </div>

            <div className="space-y-2">
              <label className="text-sm font-medium" htmlFor="auto-assign-goal">
                Objetivo de la optimización
              </label>
              <Select
                value={autoAssignGoal}
                onValueChange={(value) => setAutoAssignGoal(value as AutoAssignGoal)}
              >
                <SelectTrigger id="auto-assign-goal" className="w-full">
                  <SelectValue placeholder="Elige el objetivo de la optimización" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="rebalance">Reasignar para equilibrar la carga</SelectItem>
                  <SelectItem value="clarify">Aclarar un único responsable por actividad</SelectItem>
                  <SelectItem value="expedite">Agilizar los traspasos de ejecución en obra</SelectItem>
                </SelectContent>
              </Select>
            </div>

            {autoAssignSuggestions.length > 0 ? (
              <div className="space-y-3">
                {autoAssignSuggestions.map((suggestion) => (
                  <div key={suggestion.activity} className="rounded-lg border bg-muted/20 p-4">
                    <div className="font-semibold text-foreground">{suggestion.activity}</div>
                    <div className="mt-2 text-sm text-muted-foreground">{suggestion.rationale}</div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="rounded-lg border border-dashed bg-muted/20 p-4 text-sm text-muted-foreground">
                {workloadAnalysis.busiestLane} es el objetivo de reequilibrio actual. Genera propuestas para ver los cambios de rol sugeridos por la IA antes de aplicarlos.
              </div>
            )}
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={() => setAutoAssignDialogOpen(false)}>
              Cerrar
            </Button>
            <Button
              variant="outline"
              onClick={() =>
                setAutoAssignSuggestions(
                  buildAutoAssignSuggestions(filteredData, autoAssignGoal, workloadAnalysis.busiestLane),
                )
              }
            >
              Generar propuestas
            </Button>
            <Button
              disabled={autoAssignSuggestions.length === 0}
              onClick={() => {
                setRaciRows((prev) =>
                  prev.map((row) => {
                    const suggestion = autoAssignSuggestions.find(
                      (item) => item.activity === row.activity,
                    );
                    return suggestion ? { ...row, ...suggestion.changes } : row;
                  }),
                );
                setAutoAssignSummary(
                  `Propuestas de IA aplicadas a ${autoAssignSuggestions.length} actividades. ${
                    autoAssignGoal === 'rebalance'
                      ? 'Carga de trabajo reequilibrada'
                      : autoAssignGoal === 'clarify'
                        ? 'Responsabilidad aclarada'
                        : 'Traspasos de ejecución agilizados'
                  }`,
                );
                setAutoAssignDialogOpen(false);
                setAutoAssignSuggestions([]);
              }}
            >
              Aplicar propuestas
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
