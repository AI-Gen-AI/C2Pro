/**
 * Test Suite ID: TS-P0D-REPORT-UI-001
 * Current State Report view.
 *
 * Every section states whether data is available, how fresh it is, and how
 * well it traces back to source evidence. Unknown values are named as
 * unknown; they are never rendered as zero.
 */
"use client";

import { categoryLabelEs } from "@/lib/ui/project-labels";
import type { ReactNode } from "react";
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import type {
  CurrentStateReport,
  DecisionProposalsSection,
  SourceDiscrepanciesSection,
  SourceDiscrepancyEvidence,
  SourceDiscrepancyItem,
} from "@/lib/api/generated/models";
import {
  LEVEL_CLASSES,
  LEVEL_LABELS,
  STATUS_CLASSES,
  STATUS_LABELS,
  TIER_CLASSES,
  TIER_LABELS,
  documentStatusLabel,
  formatDate,
  formatDateTime,
  formatMoney,
  formatScore,
  healthStateLabel,
  humanize,
  sectionLabel,
  tierLabel,
} from "./current-state-format";

type ReportSections = CurrentStateReport["sections"];
// `decision_proposals` and `source_discrepancies` are optional in the generated contract:
// an older backend omits them and the view then renders nothing for them.
type Sections = ReportSections;
/**
 * The generated contract promises two complete sources, but the report is external data:
 * read the identity fields defensively so a partial pair is never linked as evidence.
 */
type DiscrepancySource = Omit<
  SourceDiscrepancyEvidence,
  "document_id" | "revision_id" | "source_locator"
> & {
  document_id?: string | null;
  revision_id?: string | null;
  source_locator?: string | null;
};

type SectionEnvelope = Pick<
  Sections["documents"],
  | "status"
  | "status_reason"
  | "source_domain"
  | "source_as_of"
  | "source_ref"
  | "evidence_tier"
  | "evidence_note"
>;

const CONTENT_SECTION_ORDER = [
  "documents",
  "health",
  "missing_evidence",
  "coherence",
  "alerts",
  "source_discrepancies",
  "decision_proposals",
  "hitl",
  "budget",
  "wbs",
  "stakeholders",
  "raci",
  "risks",
  "obligations",
  "schedule",
] as const;

type ContentSectionKey = (typeof CONTENT_SECTION_ORDER)[number];

const HEADING_CLASS = "text-base font-semibold leading-none tracking-tight";

export function CurrentStateReportView({
  report,
}: {
  report: CurrentStateReport;
}) {
  const sections: Sections = report.sections;

  return (
    <div className="space-y-6">
      <header data-testid="report-header" className="border-b pb-4">
        <p className="text-xs uppercase tracking-wide text-muted-foreground">
          Estado actual · Generado {formatDateTime(report.generated_at)}
        </p>
        <div className="mt-2 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="text-2xl font-semibold leading-tight">
              {report.project.name}
            </h2>
            <p className="mt-1 text-sm text-muted-foreground">
              {report.project.code ? `${report.project.code} · ` : ""}
              Huella del informe {report.content_fingerprint.slice(0, 12)} (la misma
              huella significa el mismo estado)
            </p>
          </div>
          {report.project.status ? (
            <Badge variant="outline">{humanize(report.project.status)}</Badge>
          ) : null}
        </div>
      </header>

      <ExecutiveSummary sections={sections} />

      <div className="grid gap-4 lg:grid-cols-2">
        {CONTENT_SECTION_ORDER.map((key) => {
          const envelope: SectionEnvelope | undefined = sections[key];
          if (!envelope) return null; // Older backend: do not invent decisions.
          return (
            <SectionCard key={key} sectionKey={key} section={envelope}>
              <SectionBody
                sectionKey={key}
                sections={sections}
                projectId={report.project.id}
              />
            </SectionCard>
          );
        })}
      </div>

      <EvidenceQuality sections={sections} />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Summary
// ---------------------------------------------------------------------------

function ExecutiveSummary({ sections }: { sections: Sections }) {
  const summary = sections.executive_summary.data;
  if (!summary) {
    return null;
  }
  const notCovered = [
    { label: "Aún no modelado", keys: summary.not_modeled_section_keys },
    { label: "No disponible", keys: summary.unavailable_section_keys },
    { label: "No se pudo cargar", keys: summary.error_section_keys },
  ].filter((group) => group.keys.length > 0);
  const coherenceIsIncomplete =
    sections.coherence.status === "available" &&
    (sections.coherence.data?.score === null ||
      sections.coherence.data?.score === undefined ||
      (sections.coherence.data?.missing_dimensions?.length ?? 0) > 0);

  const documentCount = summary.document_count;
  const analyzedCount = summary.analyzed_document_count;
  const awaitingCount = summary.awaiting_analysis_document_count;
  let documentsFact: string;
  if (documentCount === null || documentCount === undefined) {
    documentsFact = "Desconocido";
  } else if (
    analyzedCount === null ||
    analyzedCount === undefined ||
    awaitingCount === null ||
    awaitingCount === undefined
  ) {
    documentsFact = `${documentCount} subidos (estado de los documentos cargado parcialmente)`;
  } else {
    documentsFact = `${documentCount} subidos · ${analyzedCount} analizados · ${awaitingCount} pendientes de análisis`;
  }

  return (
    <Card data-testid="executive-summary">
      <CardHeader>
        <h3 className={HEADING_CLASS}>Qué requiere atención</h3>
      </CardHeader>
      <CardContent className="space-y-4">
        {summary.attention_items.length > 0 ? (
          <ul className="space-y-2">
            {summary.attention_items.map((entry) => (
              <li
                key={`${entry.kind}-${entry.section_key}`}
                data-testid="attention-item"
                className="flex flex-wrap items-center gap-2 text-sm"
              >
                <Badge
                  variant="outline"
                  className={cn(LEVEL_CLASSES[entry.level])}
                >
                  {LEVEL_LABELS[entry.level] ?? entry.level}
                </Badge>
                <span>{entry.message}</span>
                <span className="text-xs text-muted-foreground">
                  {sectionLabel(entry.section_key)}
                </span>
              </li>
            ))}
          </ul>
        ) : notCovered.length > 0 ||
          coherenceIsIncomplete ||
          (awaitingCount !== null &&
            awaitingCount !== undefined &&
            awaitingCount > 0) ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="attention-not-evaluated"
          >
            No se ha marcado nada que requiera atención, pero esto NO es un resultado limpio:
            hay partes del proyecto sin evaluar (por ejemplo, una coherencia incompleta)
            o documentos pendientes de análisis (ver más abajo).
          </p>
        ) : (
          <p className="text-sm text-muted-foreground">
            Con los datos disponibles, nada requiere atención.
          </p>
        )}

        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          <Fact label="Documentos">{documentsFact}</Fact>
        </dl>

        {notCovered.length > 0 ? (
          <div className="space-y-1 rounded-md bg-muted/40 p-3 text-sm">
            <p className="font-medium">Este informe no cubre todo</p>
            {notCovered.map((group) => (
              <p key={group.label} className="text-muted-foreground">
                {group.label}: {group.keys.map(sectionLabel).join(", ")}
              </p>
            ))}
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs uppercase tracking-wide text-muted-foreground">
        {label}
      </dt>
      <dd className="mt-1">{children}</dd>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Section shell
// ---------------------------------------------------------------------------

const SNAPSHOT_REF_PREFIX = "project_snapshot:";

function sourceLine(section: SectionEnvelope): string {
  const asOf = section.source_as_of
    ? `A fecha de ${formatDateTime(section.source_as_of)}`
    : "Los registros de origen no tienen fecha";
  const ref = section.source_ref;
  if (ref && ref.startsWith(SNAPSHOT_REF_PREFIX)) {
    return `${asOf} · instantánea ${ref.slice(SNAPSHOT_REF_PREFIX.length, SNAPSHOT_REF_PREFIX.length + 8)}`;
  }
  return asOf;
}

function SectionCard({
  sectionKey,
  section,
  children,
}: {
  sectionKey: ContentSectionKey;
  section: SectionEnvelope;
  children: ReactNode;
}) {
  const available = section.status === "available";
  const headingId = `section-${sectionKey}-heading`;
  return (
    <Card
      data-testid={`section-${sectionKey}`}
      aria-labelledby={headingId}
      className="print:break-inside-avoid"
    >
      <CardHeader className="space-y-2">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <h3 id={headingId} className={HEADING_CLASS}>
            {sectionLabel(sectionKey)}
          </h3>
          <div className="flex flex-wrap gap-1.5">
            <Badge
              data-testid="section-status"
              variant="outline"
              className={cn(STATUS_CLASSES[section.status])}
            >
              {STATUS_LABELS[section.status] ?? section.status}
            </Badge>
            <Badge
              data-testid="evidence-tier"
              variant="outline"
              className={cn(TIER_CLASSES[section.evidence_tier])}
            >
              {tierLabel(sectionKey, section.evidence_tier)}
            </Badge>
          </div>
        </div>
        {available ? (
          <p
            data-testid="section-source"
            className="text-xs text-muted-foreground"
          >
            {sourceLine(section)}
          </p>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {available ? (
          children
        ) : (
          <p data-testid="section-reason" className="text-muted-foreground">
            {section.status_reason}
          </p>
        )}
        {section.evidence_note ? (
          <p
            data-testid="evidence-note"
            className="text-xs text-muted-foreground"
          >
            {section.evidence_note}
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

function SectionBody({
  sectionKey,
  sections,
  projectId,
}: {
  sectionKey: ContentSectionKey;
  sections: Sections;
  projectId: string;
}) {
  switch (sectionKey) {
    case "documents":
      return <DocumentsBody data={sections.documents.data} />;
    case "health":
      return <HealthBody data={sections.health.data} />;
    case "missing_evidence":
      return <MissingEvidenceBody data={sections.missing_evidence.data} />;
    case "coherence":
      return <CoherenceBody data={sections.coherence.data} />;
    case "alerts":
      return <AlertsBody data={sections.alerts.data} />;
    case "source_discrepancies":
      return (
        <SourceDiscrepanciesBody
          data={sections.source_discrepancies?.data}
          projectId={projectId}
        />
      );
    case "decision_proposals":
      return (
        <DecisionProposalsBody
          data={sections.decision_proposals?.data}
          projectId={projectId}
        />
      );
    case "hitl":
      return <HitlBody data={sections.hitl.data} />;
    case "budget":
      return <BudgetBody data={sections.budget.data} />;
    case "wbs":
      return <WbsBody data={sections.wbs.data} />;
    case "stakeholders":
      return <StakeholdersBody data={sections.stakeholders.data} />;
    case "raci":
      return <RaciBody data={sections.raci.data} />;
    default:
      return null;
  }
}

type RevisionBoundDiscrepancySource = DiscrepancySource & {
  document_id: string;
  revision_id: string;
  source_locator: string;
};

function sourceHash(source: DiscrepancySource): string | null {
  return (
    source.blob_sha256 ??
    source.source_quote_sha256 ??
    source.unit_sha256 ??
    null
  );
}

function isRevisionBoundSource(
  source: DiscrepancySource,
): source is RevisionBoundDiscrepancySource {
  return Boolean(
    source.document_id &&
    source.revision_id &&
    source.source_locator &&
    sourceHash(source),
  );
}

function discrepancyEvidenceHref(
  projectId: string,
  source: RevisionBoundDiscrepancySource,
): string {
  const base = `/projects/${encodeURIComponent(projectId)}/evidence?documentId=${encodeURIComponent(source.document_id)}&revisionId=${encodeURIComponent(source.revision_id)}`;
  if (source.role !== "original_source_row" || !source.blob_sha256) return base;
  return `${base}&locator=${encodeURIComponent(source.source_locator)}&expectedHash=${encodeURIComponent(source.blob_sha256)}`;
}

function DiscrepancyEvidence({
  finding,
  projectId,
}: {
  finding: SourceDiscrepancyItem;
  projectId: string;
}) {
  const sources: readonly DiscrepancySource[] = finding.sources ?? [];
  const evidenceSources = sources.filter(isRevisionBoundSource);
  const relative =
    finding.compared_values?.deadline_basis === "RELATIVE_TO_COMMENCEMENT";
  const expectedSources = relative ? 3 : 2;
  const quotes = evidenceSources.filter(
    (source) => source.role === "verified_document_quote",
  );
  const rows = evidenceSources.filter(
    (source) => source.role === "original_source_row",
  );
  const [firstQuote, secondQuote] = quotes;
  const hasCompleteComparison =
    sources.length === expectedSources &&
    evidenceSources.length === expectedSources &&
    rows.length === 1 &&
    quotes.length === expectedSources - 1 &&
    (!relative ||
      (firstQuote &&
        secondQuote &&
        firstQuote.document_id === secondQuote.document_id &&
        firstQuote.revision_id === secondQuote.revision_id &&
        firstQuote.source_locator !== secondQuote.source_locator));
  const displayedSources = hasCompleteComparison
    ? evidenceSources
    : evidenceSources.slice(0, 1);

  return (
    <div className="space-y-2 border-t pt-2">
      {displayedSources.map((source) => {
        const hash = sourceHash(source);
        return (
          <div
            key={`${source.document_id}:${source.revision_id}:${source.source_locator}`}
            className="space-y-1 text-xs"
          >
            <p className="break-words text-muted-foreground">
              {source.role === "original_source_row"
                ? "Fila original del XLSX"
                : "Cita de origen verificada"}
              {" · "}localizador {source.source_locator}
              {" · "}huella {hash}
            </p>
            {source.source_quote ? (
              <blockquote className="border-l-2 pl-2 text-muted-foreground">
                {source.source_quote}
              </blockquote>
            ) : null}
            <Link
              data-testid="source-discrepancy-evidence-link"
              className="inline-block text-primary underline underline-offset-2"
              href={discrepancyEvidenceHref(projectId, source)}
            >
              {source.role === "original_source_row"
                ? "Ver la fila original y la huella del archivo"
                : "Ver la versión fijada del documento de origen"}
            </Link>
          </div>
        );
      })}
      {!hasCompleteComparison ? (
        <p
          data-testid="source-discrepancy-unverified-source"
          className="text-xs text-muted-foreground"
        >
          {relative
            ? "Fuente sin verificar: el plazo derivado necesita dos citas contractuales y una fila original del cronograma."
            : "Fuente sin verificar: esta comparación aún no tiene dos fuentes vinculadas a una versión, un localizador y una huella."}{" "}
          Siguiente paso: localizar y verificar la fuente que falta antes de tratarlo
          como una discrepancia confirmada.
        </p>
      ) : null}
    </div>
  );
}

function SourceDiscrepanciesBody({
  data,
  projectId,
}: {
  data: SourceDiscrepanciesSection["data"];
  projectId: string;
}) {
  if (!data) return null;
  return (
    <div data-testid="current-state-source-discrepancies" className="space-y-3">
      <p className="text-xs text-muted-foreground">
        Solo observaciones: no son incumplimientos confirmados, ni líneas base aprobadas de presupuesto o cronograma,
        ni se incluyen en el índice de coherencia.
      </p>
      {data.items.map((finding, index) => (
        <article
          key={`${finding.rule_id}:${index}`}
          data-testid="source-discrepancy-item"
          className="space-y-2 rounded-md border p-3"
        >
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline">Provisional · requiere revisión humana</Badge>
          </div>
          <p className="font-medium">{finding.summary}</p>
          <dl className="grid grid-cols-[max-content_1fr] gap-x-2 gap-y-1 text-xs">
            {Object.entries(finding.compared_values).map(([key, value]) => (
              <div key={key} className="contents">
                <dt className="text-muted-foreground">{humanize(key)}</dt>
                <dd className="break-words">{String(value)}</dd>
              </div>
            ))}
          </dl>
          <DiscrepancyEvidence finding={finding} projectId={projectId} />
          <p className="text-xs text-muted-foreground">
            Los enlaces abren la versión fijada o vuelven a verificar la fila original del XLSX.
            No se garantiza que la cita aparezca resaltada.
          </p>
        </article>
      ))}
    </div>
  );
}

function DecisionProposalsBody({
  data,
  projectId,
}: {
  data: DecisionProposalsSection["data"];
  projectId: string;
}) {
  if (!data) return null;
  return (
    <ul data-testid="current-state-decision-proposals" className="space-y-3">
      {data.items.map((proposal) => (
        <li
          key={`${proposal.analysis_id}:${proposal.title}`}
          className="space-y-1 rounded-md border p-2"
        >
          <p className="font-semibold">
            {proposal.title} · {proposal.priority_proposal}
          </p>
          <p>{proposal.proposed_action}</p>
          <p className="text-xs text-muted-foreground">
            Propuesta, requiere revisión humana · Impacto:{" "}
            {proposal.risk_impact ?? "sin evaluar"}
          </p>
          <p className="text-xs text-muted-foreground">
            {proposal.clause_ref ? `Cláusula ${proposal.clause_ref}` : "Origen verificado"}
          </p>
          {proposal.source_quote ? (
            <blockquote className="border-l-2 pl-2 text-xs">
              {proposal.source_quote}
            </blockquote>
          ) : null}
          <Link
            className="inline-block text-xs text-primary underline underline-offset-2"
            href={`/projects/${encodeURIComponent(projectId)}/evidence?documentId=${encodeURIComponent(proposal.source_document_id)}&revisionId=${encodeURIComponent(proposal.source_revision_id)}`}
          >
            Ver la versión del documento de origen
          </Link>
          <p className="text-xs text-muted-foreground">
            Abre la versión de origen fijada si está disponible; la localización de la cláusula o la página
            y la interpretación de la IA aún no están verificadas.
          </p>
        </li>
      ))}
    </ul>
  );
}

function Counts({
  counts,
  label = humanize,
}: {
  counts: Record<string, number>;
  label?: (key: string) => string;
}) {
  const entries = Object.entries(counts);
  if (entries.length === 0) {
    return null;
  }
  return (
    <div className="flex flex-wrap gap-1.5">
      {entries.map(([key, count]) => (
        <Badge key={key} variant="secondary">
          {label(key)}: {count}
        </Badge>
      ))}
    </div>
  );
}

function Note({ testId, children }: { testId?: string; children: ReactNode }) {
  return (
    <p
      data-testid={testId}
      className="rounded-md bg-muted/40 px-2 py-1 text-xs text-muted-foreground"
    >
      {children}
    </p>
  );
}

// ---------------------------------------------------------------------------
// Section bodies
// ---------------------------------------------------------------------------

type SectionData<K extends keyof ReportSections> = NonNullable<
  ReportSections[K]
>["data"];

function DocumentsBody({ data }: { data: SectionData<"documents"> }) {
  if (!data) return null;
  return (
    <>
      <p>
        <span className="text-lg font-semibold">{data.total}</span> documento(s)
      </p>
      <Counts counts={data.by_lifecycle_status} label={documentStatusLabel} />
      {data.counts_are_partial ? (
        <Note testId="partial-note">
          Los recuentos cubren los documentos que se pudieron cargar, no los {data.total}.
        </Note>
      ) : null}
      <ul className="divide-y">
        {data.items.map((document) => (
          <li
            key={document.id}
            className="flex flex-wrap justify-between gap-2 py-1.5"
          >
            <span className="font-medium">{document.filename}</span>
            <span className="text-muted-foreground">
              {humanize(document.document_type)} ·{" "}
              {documentStatusLabel(document.lifecycle_status)}
              {document.version > 1 ? ` · v${document.version}` : ""}
            </span>
            {document.trusted_revision ? (
              <span
                className="basis-full text-xs text-muted-foreground"
                data-testid="document-trusted-revision"
                data-rev-no={document.trusted_revision.rev_no}
                data-blob-hash={document.trusted_revision.blob_hash}
              >
                Versión de confianza {document.trusted_revision.rev_no} · SHA-256{" "}
                {document.trusted_revision.blob_hash.slice(0, 12)}
              </span>
            ) : null}
            {document.pending_revision ? (
              <span
                className="basis-full text-xs text-amber-700"
                data-testid="document-pending-revision"
                data-rev-no={document.pending_revision.rev_no}
                data-blob-hash={document.pending_revision.blob_hash}
              >
                La versión {document.pending_revision.rev_no} está pendiente de aprobación
                (nada de lo mostrado se deriva de ella) · SHA-256{" "}
                {document.pending_revision.blob_hash.slice(0, 12)}
              </span>
            ) : null}
          </li>
        ))}
      </ul>
      {data.truncated ? (
        <Note>Se muestran los primeros {data.items.length} documentos.</Note>
      ) : null}
    </>
  );
}

/**
 * The six canonical Health categories (MASTER). No composite: there is no canonical six-category
 * roll-up yet, and an unknown category is named as unknown, never scored.
 */
function HealthBody({ data }: { data: SectionData<"health"> }) {
  if (!data) return null;
  return (
    <>
      <p
        data-testid="health-granularity"
        className="text-xs text-muted-foreground"
      >
        {data.evidence_granularity === "clause"
          ? "La evidencia es por cláusula: cada recuento se refiere a cláusulas concretas de los documentos analizados."
          : data.evidence_granularity === "document"
            ? "La evidencia es solo del documento completo: los recuentos se refieren a documentos, no a cláusulas concretas."
            : `Nivel de detalle de la evidencia: ${data.evidence_granularity}`}
      </p>
      <ul className="space-y-2">
        {data.categories.map((category) => {
          const missing = (category.missing_data ?? []).join("; ");
          return (
            <li
              key={category.category}
              data-testid="health-category"
              data-category={category.category}
              data-state={category.state}
              data-evidence-count={String(category.evidence_count)}
              data-missing-data={missing}
              data-gap={category.gap ?? ""}
              className="rounded-md border p-2"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium">{categoryLabelEs(category.category)}</span>
                <span>{healthStateLabel(category.state)}</span>
              </div>
              <p className="text-xs text-muted-foreground">
                {category.evidence_count > 0
                  ? `${category.evidence_count} referencia(s) de evidencia`
                  : "Sin evidencia citada"}
              </p>
              {missing ? (
                <p className="text-xs text-muted-foreground">
                  Falta: {missing}
                </p>
              ) : null}
              {category.gap ? (
                <p className="text-xs text-muted-foreground">
                  Siguiente paso: {category.gap}
                </p>
              ) : null}
            </li>
          );
        })}
      </ul>
    </>
  );
}

function MissingEvidenceBody({
  data,
}: {
  data: SectionData<"missing_evidence">;
}) {
  if (!data) return null;
  return (
    <ul className="list-disc space-y-1 pl-5">
      {data.items.map((gap) => (
        <li key={`${gap.source_domain}-${gap.subject}-${gap.description}`}>
          <span className="text-muted-foreground">
            {sectionLabel(gap.source_domain)} · {humanize(gap.subject)}:
          </span>{" "}
          {gap.description}
        </li>
      ))}
    </ul>
  );
}

function CoherenceBody({ data }: { data: SectionData<"coherence"> }) {
  if (!data) return null;
  const scoreIsUnknown = data.score === null || data.score === undefined;
  return (
    <>
      <p>
        Índice:{" "}
        <span className="font-semibold">
          {scoreIsUnknown ? "SIN EVALUAR" : formatScore(data.score)}
        </span>
        {data.score_version ? (
          <span className="text-muted-foreground"> · {data.score_version}</span>
        ) : null}
      </p>
      {data.score_reason ? (
        <p className="text-muted-foreground">
          Motivo: {humanize(data.score_reason)}
        </p>
      ) : null}
      {(data.missing_dimensions ?? []).length > 0 ? (
        <p className="text-muted-foreground">
          Falta evidencia de:{" "}
          {(data.missing_dimensions ?? []).map(humanize).join(", ")}
        </p>
      ) : null}
      <p className="text-muted-foreground">
        Hallazgos de la última evaluación: {data.evaluation_alert_count}
      </p>
      {data.last_activity_at ? (
        <p className="text-xs text-muted-foreground">
          Última actividad del proyecto considerada:{" "}
          {formatDateTime(data.last_activity_at)}
        </p>
      ) : null}
    </>
  );
}

function AlertsBody({ data }: { data: SectionData<"alerts"> }) {
  if (!data) return null;
  const closed = data.total - data.open_count;
  return (
    <>
      <p>
        <span className="text-lg font-semibold">{data.open_count}</span> abiertas ·{" "}
        {closed} cerradas
        {data.overdue_open_count > 0 ? (
          <span className="text-amber-700 dark:text-amber-300">
            {" "}
            · {data.overdue_open_count} fuera de plazo (SLA)
          </span>
        ) : null}
      </p>
      <Counts counts={data.open_by_severity} />
      <ul className="divide-y">
        {data.items.map((alert) => (
          <li key={alert.id} data-testid="alert-row" className="space-y-1 py-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant="secondary">{humanize(alert.severity)}</Badge>
              {alert.overdue ? (
                <Badge variant="outline" className={cn(LEVEL_CLASSES.warning)}>
                  Vencida
                </Badge>
              ) : null}
              <span className="font-medium">{alert.title}</span>
            </div>
            <p className="text-xs text-muted-foreground">
              {humanize(alert.category)} · creada el {formatDate(alert.created_at)}
              {alert.sla_due_at
                ? ` · responder antes del ${formatDateTime(alert.sla_due_at)}`
                : ""}{" "}
              · {TIER_LABELS[alert.evidence_tier] ?? alert.evidence_tier}
            </p>
          </li>
        ))}
      </ul>
      {data.truncated ? (
        <Note>Se muestran las primeras {data.items.length} alertas abiertas.</Note>
      ) : null}
    </>
  );
}

function HitlBody({ data }: { data: SectionData<"hitl"> }) {
  if (!data) return null;
  return (
    <>
      <p>
        <span className="text-lg font-semibold">{data.pending_count}</span>{" "}
        pendientes de decisión
      </p>
      <p data-testid="hitl-overdue" className="text-muted-foreground">
        Fuera de plazo:{" "}
        {data.overdue_count === null || data.overdue_count === undefined
          ? "Desconocido (no se pudieron cargar todos los elementos pendientes)"
          : data.overdue_count}
      </p>
      <ul className="divide-y">
        {data.items.map((review) => (
          <li
            key={review.item_id}
            className="flex flex-wrap justify-between gap-2 py-1.5"
          >
            <span>
              {humanize(review.item_type)} · impacto {humanize(review.impact_level)}
            </span>
            <span
              className={cn(
                "text-muted-foreground",
                review.overdue && "text-amber-700 dark:text-amber-300",
              )}
            >
              {review.overdue ? "Vencido · " : ""}vence el{" "}
              {formatDateTime(review.sla_due_date)}
            </span>
          </li>
        ))}
      </ul>
      {data.truncated ? (
        <Note>
          Se muestran {data.items.length} de {data.pending_count} elementos.
        </Note>
      ) : null}
    </>
  );
}

function BudgetBody({ data }: { data: SectionData<"budget"> }) {
  if (!data) return null;
  return (
    <>
      <dl className="grid grid-cols-3 gap-2">
        <Fact label="Total">
          {formatMoney(data.total_budget, data.currency)}
        </Fact>
        <div data-testid="budget-spend">
          <Fact label="Gasto">
            {data.spend_recorded &&
            data.spent_amount !== null &&
            data.spent_amount !== undefined
              ? formatMoney(data.spent_amount, data.currency)
              : "Gasto no disponible / desconocido"}
          </Fact>
        </div>
        <div data-testid="budget-remaining">
          <Fact label="Pendiente">
            {data.remaining_budget === null ||
            data.remaining_budget === undefined
              ? "No se muestra"
              : formatMoney(data.remaining_budget, data.currency)}
          </Fact>
        </div>
      </dl>
      <ul className="divide-y">
        {data.items.map((line) => (
          <li key={line.id} className="flex justify-between gap-2 py-1.5">
            <span>
              <span className="text-muted-foreground">{line.code}</span>{" "}
              {line.name}
            </span>
            <span>{formatMoney(line.amount, data.currency)}</span>
          </li>
        ))}
      </ul>
      {data.notes.map((note) => (
        <Note key={note}>{note}</Note>
      ))}
    </>
  );
}

function WbsBody({ data }: { data: SectionData<"wbs"> }) {
  if (!data) return null;
  return (
    <>
      <p data-testid="wbs-scope" className="font-medium">
        {data.scope_label}
        {data.approved ? null : (
          <span className="font-normal text-muted-foreground">
            {" "}
            · alcance del proyecto sin aprobar
          </span>
        )}
      </p>
      <p>
        <span className="text-lg font-semibold">{data.item_count}</span> elemento(s)
        · {data.root_count} de primer nivel · {data.leaf_count} finales · nivel máximo{" "}
        {data.max_level}
      </p>
      <p data-testid="wbs-coverage" className="text-muted-foreground">
        {data.items_with_budget} de {data.item_count} con presupuesto ·{" "}
        {data.items_with_planned_dates} de {data.item_count} con fecha de inicio
        y fin previstas
      </p>
      <Counts counts={data.by_item_type} />
      <ul className="divide-y">
        {data.roots.map((node) => (
          <li
            key={node.id}
            className="flex flex-wrap justify-between gap-2 py-1.5"
          >
            <span>
              <span className="text-muted-foreground">{node.code}</span>{" "}
              {node.name}
            </span>
            <span className="text-xs text-muted-foreground">
              {node.item_type ? `${humanize(node.item_type)} · ` : ""}
              {TIER_LABELS[node.evidence_tier] ?? node.evidence_tier}
            </span>
          </li>
        ))}
      </ul>
      {data.truncated ? (
        <Note>Se muestran los primeros {data.roots.length} elementos de primer nivel.</Note>
      ) : null}
    </>
  );
}

function StakeholdersBody({ data }: { data: SectionData<"stakeholders"> }) {
  if (!data) return null;
  return (
    <>
      <p>
        <span className="text-lg font-semibold">{data.total}</span>{" "}
        parte(s) interesada(s)
      </p>
      <p data-testid="key-players" className="text-muted-foreground">
        Actores clave:{" "}
        {data.key_player_count === null || data.key_player_count === undefined
          ? "Desconocido (no se pudieron cargar todas las partes interesadas)"
          : data.key_player_count}
      </p>
      <Counts counts={data.by_quadrant} />
      {data.counts_are_partial ? (
        <Note testId="partial-note">
          Los recuentos cubren las partes interesadas que se pudieron cargar, no las{" "}
          {data.total}.
        </Note>
      ) : null}
      <ul className="divide-y">
        {data.items.map((person) => (
          <li
            key={person.id}
            className="flex flex-wrap justify-between gap-2 py-1.5"
          >
            <span>
              <span className="font-medium">{person.name ?? "Sin nombre"}</span>
              {person.role ? (
                <span className="text-muted-foreground"> · {person.role}</span>
              ) : null}
            </span>
            <span className="text-xs text-muted-foreground">
              {TIER_LABELS[person.evidence_tier] ?? person.evidence_tier}
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}

function RaciBody({ data }: { data: SectionData<"raci"> }) {
  if (!data) return null;
  return (
    <>
      <p>
        <span className="text-lg font-semibold">{data.task_count}</span> tarea(s)
        · {data.assignment_count} asignación(es) ·{" "}
        {data.verified_assignment_count} verificadas
      </p>
      {data.tasks_without_accountable > 0 ? (
        <p className="text-amber-700 dark:text-amber-300">
          {data.tasks_without_accountable} tarea(s) sin responsable final
        </p>
      ) : null}
      <ul className="divide-y">
        {data.tasks.map((task) => (
          <li key={task.task_code} className="space-y-0.5 py-1.5">
            <span>
              <span className="text-muted-foreground">{task.task_code}</span>{" "}
              {task.task_name}
            </span>
            <p className="text-xs text-muted-foreground">
              Responsable final:{" "}
              {task.accountable.length > 0
                ? task.accountable.join(", ")
                : "ninguno"}{" "}
              · Ejecuta:{" "}
              {task.responsible.length > 0
                ? task.responsible.join(", ")
                : "ninguno"}
            </p>
          </li>
        ))}
      </ul>
    </>
  );
}

// ---------------------------------------------------------------------------
// Evidence quality
// ---------------------------------------------------------------------------

function EvidenceQuality({ sections }: { sections: Sections }) {
  const data = sections.evidence_quality.data;
  if (!data) return null;
  return (
    <Card
      data-testid="evidence-quality"
      aria-labelledby="evidence-quality-heading"
      className="print:break-inside-avoid"
    >
      <CardHeader>
        <h3 id="evidence-quality-heading" className={HEADING_CLASS}>
          Calidad de la evidencia
        </h3>
      </CardHeader>
      <CardContent>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b text-xs uppercase text-muted-foreground">
              <tr>
                <th scope="col" className="py-2 pr-3 font-medium">
                  Sección
                </th>
                <th scope="col" className="py-2 pr-3 font-medium">
                  Estado
                </th>
                <th scope="col" className="py-2 pr-3 font-medium">
                  Vínculo con la fuente
                </th>
                <th scope="col" className="py-2 pr-3 font-medium">
                  Motivo
                </th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row) => (
                <tr
                  key={row.section_key}
                  data-testid="evidence-quality-row"
                  className="border-b last:border-b-0"
                >
                  <td className="py-2 pr-3">{sectionLabel(row.section_key)}</td>
                  <td className="py-2 pr-3">
                    {STATUS_LABELS[row.status] ?? row.status}
                  </td>
                  <td className="py-2 pr-3">
                    {tierLabel(row.section_key, row.evidence_tier)}
                  </td>
                  <td className="py-2 pr-3 text-muted-foreground">
                    {row.evidence_note ?? ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </CardContent>
    </Card>
  );
}
