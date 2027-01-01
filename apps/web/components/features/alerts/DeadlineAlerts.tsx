/** Test Suite ID: JV1-DEADLINE-ALERTS-UI */
"use client";

import Link from "next/link";
import { CalendarClock, FileText } from "lucide-react";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { severityToToken } from "@/lib/ui/severity-tokens";

import { friendlyError } from "@/lib/ui/user-messages";
import { DeadlineHistory } from "./DeadlineHistory";
import {
  DateLabel,
  daysLabel,
  daysRemainingFor,
  deadlineHeading,
  FILTER_LABELS,
  FORECAST_LABELS,
  SEVERITY_LABELS,
  statusKey,
  UNRESOLVED_LABELS,
  USER_STATES,
  type DeadlineAlert,
  type DeadlineStatusChange,
  type StatusKey,
  type UserState,
} from "./deadline-presentation";

export type {
  DeadlineAlert,
  DeadlineStatusChange,
} from "./deadline-presentation";

type Props = {
  alerts: readonly DeadlineAlert[];
  // Fixture calendar date only. Live alerts use days_remaining from G1.
  today?: string;
  mode?: "alerts" | "milestones";
  onStatusChange?: (
    alertId: string,
    change: DeadlineStatusChange,
  ) => Promise<void>;
};

const evidenceClass =
  "inline-flex items-center gap-1.5 text-sm font-medium text-primary-text underline underline-offset-4";

function DeadlineAlertCard({
  alert,
  today,
  onStatusChange,
  mode,
}: Omit<Props, "alerts"> & { alert: DeadlineAlert }) {
  const uid = useId();
  const evidenceId = `${uid}-evidencia`;
  const trigger = useRef<HTMLButtonElement>(null);
  const select = useRef<HTMLSelectElement>(null);
  const commentField = useRef<HTMLTextAreaElement>(null);
  const inFlight = useRef(false);
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState<UserState | "">("");
  const [comment, setComment] = useState("");
  const [error, setError] = useState<"status" | "comment" | "save" | null>(
    null,
  );
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const { status, evidence } = alert;
  const { title, citation } = deadlineHeading(evidence);
  const required = value === "atRisk" || value === "fulfilled";
  const days = daysRemainingFor(alert, today);
  const displayStatus = statusKey(alert, days);
  const remaining = daysLabel(days, displayStatus === "fulfilled");
  const fixed = alert.dueDate !== null;
  const manualSource = status.source === "user" && displayStatus !== "overdue";
  const live = Boolean(alert.alertId);
  const Heading = fixed ? "h3" : "h4";

  useEffect(() => {
    if (editing) select.current?.focus();
  }, [editing]);

  function openEditor() {
    if (editing) return;
    setValue(status.source === "user" ? status.value : "");
    setComment(status.source === "user" ? (status.comment ?? "") : "");
    setError(null);
    setEditing(true);
  }

  function closeEditor() {
    setEditing(false);
    trigger.current?.focus();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inFlight.current || !onStatusChange) return;
    if (!value) {
      setError("status");
      select.current?.focus();
      return;
    }
    const text = comment.trim();
    if (required && !text) {
      setError("comment");
      commentField.current?.focus();
      return;
    }
    inFlight.current = true;
    setSaving(true);
    setError(null);
    try {
      await onStatusChange(alert.id, { value, comment: text || null });
      closeEditor();
    } catch (failure) {
      setSaveError(friendlyError(failure, "No se pudo guardar el estado"));
      setError("save");
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  return (
    <article aria-labelledby={`${uid}-title`} className="min-w-0">
      <Card className="h-full overflow-hidden p-0">
        <div className="space-y-4 p-4 sm:p-5">
          <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-2">
            <Heading
              id={`${uid}-title`}
              className="min-w-0 break-words text-base font-semibold"
            >
              {title}
            </Heading>
            {fixed && alert.severity ? (
              <Badge
                variant="outline"
                className={severityToToken(alert.severity)}
              >
                Gravedad {SEVERITY_LABELS[alert.severity]}
              </Badge>
            ) : null}
          </div>
          <dl className="grid items-start gap-3 rounded-md bg-muted/60 p-3 sm:grid-cols-2 sm:gap-4">
            {alert.dueDate ? (
              <div>
                <dt className="text-xs font-medium text-muted-foreground">
                  Fecha contractual
                </dt>
                <dd className="text-sm font-semibold">
                  <DateLabel value={alert.dueDate} />
                </dd>
                {remaining ? (
                  <dd className="text-xs text-muted-foreground">{remaining}</dd>
                ) : null}
              </div>
            ) : (
              <div>
                <dt className="text-xs font-medium text-muted-foreground">
                  Fecha contractual
                </dt>
                <dd className="text-sm">
                  {UNRESOLVED_LABELS.get(alert.unresolvedReason ?? "") ??
                    "No hay una fecha fija confirmada."}
                </dd>
              </div>
            )}
            <div>
              <dt className="text-xs font-medium text-muted-foreground">
                Estado del plazo
              </dt>
              <dd
                className={
                  displayStatus === "overdue"
                    ? "text-sm font-semibold text-destructive"
                    : "text-sm font-semibold"
                }
                aria-live="polite"
              >
                {FILTER_LABELS[displayStatus]}
                {manualSource ? (
                  <span className="block text-xs font-normal text-muted-foreground">
                    Indicado por el usuario
                  </span>
                ) : null}
              </dd>
              {manualSource && status.comment ? (
                <dd className="mt-1 break-words text-xs text-muted-foreground">
                  {status.comment}
                </dd>
              ) : null}
            </div>
            {alert.forecastStatus ? (
              <div className="border-t border-border/70 pt-2 sm:col-span-2">
                <dt className="text-xs font-medium text-muted-foreground">
                  Previsión
                </dt>
                <dd className="text-sm font-medium">
                  {FORECAST_LABELS[alert.forecastStatus]}
                  <span className="ml-2 text-xs font-normal text-muted-foreground">
                    Indicada por el usuario
                  </span>
                </dd>
              </div>
            ) : null}
          </dl>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            {onStatusChange ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                ref={trigger}
                onClick={openEditor}
                aria-expanded={editing}
                aria-controls={editing ? `${uid}-form` : undefined}
              >
                Cambiar estado
              </Button>
            ) : null}
            {evidence?.href ? (
              <Link href={evidence.href} className={evidenceClass}>
                <FileText className="size-4" aria-hidden="true" /> Ver evidencia
              </Link>
            ) : evidence ? (
              <a href={`#${evidenceId}`} className={evidenceClass}>
                <FileText className="size-4" aria-hidden="true" /> Ver evidencia
              </a>
            ) : (
              <span className="text-sm text-muted-foreground">
                Evidencia no disponible
              </span>
            )}
          </div>
          {editing ? (
            <form
              id={`${uid}-form`}
              className="grid gap-3 rounded-md border p-3"
              onSubmit={submit}
              noValidate
            >
              <div className="space-y-1">
                <label
                  htmlFor={`${uid}-status`}
                  className="block text-sm font-medium"
                >
                  Nuevo estado
                </label>
                <select
                  id={`${uid}-status`}
                  ref={select}
                  value={value}
                  disabled={saving}
                  required
                  aria-invalid={error === "status" || undefined}
                  aria-describedby={
                    error === "status" ? `${uid}-error` : undefined
                  }
                  className="w-full rounded-md border border-input bg-background px-2 py-2 text-sm"
                  onChange={(event) => {
                    setValue(event.target.value as UserState);
                    setError(null);
                  }}
                >
                  <option value="" disabled>
                    Selecciona un estado
                  </option>
                  {Object.entries(USER_STATES).map(([key, label]) => (
                    <option key={key} value={key}>
                      {live && key === "unvalidated"
                        ? "Sin confirmar (usar propuesta automática)"
                        : label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${uid}-comment`}
                  className="block text-sm font-medium"
                >
                  {required
                    ? "Comentario obligatorio"
                    : "Comentario (opcional)"}
                </label>
                <Textarea
                  id={`${uid}-comment`}
                  ref={commentField}
                  value={comment}
                  required={required}
                  disabled={saving}
                  rows={2}
                  maxLength={2000}
                  aria-invalid={error === "comment" || undefined}
                  aria-describedby={
                    error === "comment" ? `${uid}-error` : undefined
                  }
                  onChange={(event) => {
                    setComment(event.target.value);
                    if (error === "comment") setError(null);
                  }}
                />
              </div>
              {error ? (
                <p
                  role="alert"
                  id={`${uid}-error`}
                  className="text-sm text-destructive"
                >
                  {error === "status"
                    ? "Selecciona un estado."
                    : error === "comment" && value
                      ? `Escribe un comentario para marcar el plazo como «${USER_STATES[value]}».`
                      : saveError}
                </p>
              ) : null}
              <div className="flex flex-wrap gap-2">
                <Button size="sm" type="submit" disabled={saving}>
                  {saving ? "Guardando…" : "Guardar estado"}
                </Button>
                <Button
                  size="sm"
                  type="button"
                  variant="ghost"
                  disabled={saving}
                  onClick={closeEditor}
                >
                  Cancelar
                </Button>
              </div>
            </form>
          ) : null}
          {evidence ? (
            <figure
              id={evidenceId}
              tabIndex={-1}
              className="scroll-mt-4 space-y-1 border-l-2 border-primary/30 pl-3 target:rounded-sm target:bg-muted/60 focus-visible:outline-2 focus-visible:outline-ring"
            >
              <figcaption className="text-xs font-semibold">
                {citation ?? "Cláusula contractual"} ·{" "}
                {evidence.pageEnd && evidence.pageEnd > evidence.page
                  ? `Páginas ${evidence.page} a ${evidence.pageEnd}`
                  : `Página ${evidence.page}`}
              </figcaption>
              <blockquote className="whitespace-pre-wrap break-words text-sm text-muted-foreground">
                «{evidence.quote}»
              </blockquote>
            </figure>
          ) : null}
        </div>
        {fixed && mode !== "milestones" ? (
          <DeadlineHistory
            alertId={alert.alertId}
            escalations={alert.escalations}
          />
        ) : null}
      </Card>
    </article>
  );
}

export function DeadlineAlerts({
  alerts,
  today,
  onStatusChange,
  mode = "alerts",
}: Props) {
  const titleId = useId();
  const filterId = useId();
  const [filter, setFilter] = useState<StatusKey | "all">("all");
  if (!alerts.length) return null;
  const milestones = mode === "milestones";
  const visible =
    milestones && filter !== "all"
      ? alerts.filter(
          (alert) =>
            statusKey(alert, daysRemainingFor(alert, today)) === filter,
        )
      : alerts;
  const fixed = visible.filter((alert) => alert.dueDate !== null);
  if (milestones)
    fixed.sort(
      (a, b) =>
        a.dueDate!.localeCompare(b.dueDate!) ||
        deadlineHeading(a.evidence).title.localeCompare(
          deadlineHeading(b.evidence).title,
          "es",
        ),
    );
  const unresolved = visible.filter((alert) => alert.dueDate === null);
  const card = (alert: DeadlineAlert) => (
    <DeadlineAlertCard
      key={alert.id}
      alert={alert}
      today={today}
      onStatusChange={onStatusChange}
      mode={mode}
    />
  );

  return (
    <section aria-labelledby={titleId} className="space-y-3">
      <h2
        id={titleId}
        className={
          milestones
            ? "sr-only"
            : "flex items-center gap-2 text-lg font-semibold tracking-tight"
        }
      >
        {milestones ? (
          "Plazos del proyecto"
        ) : (
          <>
            <CalendarClock
              className="size-5 text-primary-text"
              aria-hidden="true"
            />{" "}
            Alertas de plazo
          </>
        )}
      </h2>
      {milestones ? (
        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor={filterId} className="text-sm font-medium">
            Filtrar por estado
          </label>
          <select
            id={filterId}
            value={filter}
            onChange={(event) =>
              setFilter(event.target.value as StatusKey | "all")
            }
            className="max-w-full rounded-md border border-input bg-background px-2 py-2 text-sm"
          >
            <option value="all">Todos los estados</option>
            {Object.entries(FILTER_LABELS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      {!visible.length ? (
        <p className="rounded-md border px-4 py-3 text-sm text-muted-foreground">
          No hay plazos con este estado.
        </p>
      ) : null}
      {fixed.length ? (
        milestones ? (
          <ol aria-label="Plazos en orden cronológico" className="space-y-3">
            {fixed.map((alert) => (
              <li key={alert.id}>{card(alert)}</li>
            ))}
          </ol>
        ) : (
          <div className="grid gap-3 lg:grid-cols-2">{fixed.map(card)}</div>
        )
      ) : null}
      {unresolved.length ? (
        <section
          aria-labelledby={`${titleId}-unresolved`}
          className="space-y-3 pt-2"
        >
          <h3 id={`${titleId}-unresolved`} className="text-base font-semibold">
            Plazos sin fecha fija
          </h3>
          <div
            className={milestones ? "space-y-3" : "grid gap-3 lg:grid-cols-2"}
          >
            {unresolved.map(card)}
          </div>
        </section>
      ) : null}
    </section>
  );
}
