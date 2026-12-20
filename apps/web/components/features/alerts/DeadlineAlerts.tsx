/** Test Suite ID: JV1-DEADLINE-ALERTS-UI */
"use client";

import { CalendarClock, FileText } from "lucide-react";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { severityToToken } from "@/lib/ui/severity-tokens";

// UI model only; do not use these fields or enums as the G1 wire contract.
type Severity = "low" | "medium" | "high" | "critical";
const USER_STATES = {
  unvalidated: "Sin validar",
  atRisk: "En riesgo",
  fulfilled: "Cumplido",
} as const;
type UserState = keyof typeof USER_STATES;
export type DeadlineStatusChange = { value: UserState; comment: string | null };
type DeadlineStatus =
  | { source: "c2pro" | "schedule" | "unvalidated" }
  | ({ source: "user" } & DeadlineStatusChange);

export type DeadlineAlert = {
  id: string;
  title: string;
  dueDate: string;
  severity: Severity;
  status: DeadlineStatus;
  escalations: readonly {
    id: string;
    date: string;
    from: Severity;
    to: Severity;
  }[];
  evidence?: { clause: string; page: number; quote: string };
};

type Props = {
  alerts: readonly DeadlineAlert[];
  // Calendar date supplied by the adapter; never infer a project timezone from the browser.
  today: string;
  onStatusChange: (
    alertId: string,
    change: DeadlineStatusChange,
  ) => Promise<void>;
};

const SEVERITY_LABELS: Record<Severity, string> = {
  low: "baja",
  medium: "media",
  high: "alta",
  critical: "crítica",
};
const SOURCE_LABELS = {
  c2pro: "Validado por C2Pro",
  schedule: "En riesgo según cronograma",
  unvalidated: "Sin validar",
};
const dateFormatter = new Intl.DateTimeFormat("es-ES", {
  dateStyle: "long",
  timeZone: "UTC",
});

function calendarDate(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ||
    date.toISOString().slice(0, 10) !== value
    ? null
    : date;
}

function DateLabel({ value }: { value: string }) {
  const date = calendarDate(value);
  return date ? (
    <time dateTime={value}>{dateFormatter.format(date)}</time>
  ) : (
    "Fecha no disponible"
  );
}

function daysLabel(dueDate: string, today: string, fulfilled: boolean) {
  const due = calendarDate(dueDate);
  const now = calendarDate(today);
  if (!due || !now) return null;
  const days = (due.getTime() - now.getTime()) / 86_400_000;
  const duration = Math.abs(days) === 1 ? "1 día" : `${Math.abs(days)} días`;
  if (fulfilled)
    return days < 0 ? `Hace ${duration}` : days > 0 ? `En ${duration}` : "Hoy";
  return days < 0
    ? `Venció hace ${duration}`
    : days === 0
      ? "Vence hoy"
      : days === 1
        ? "Queda 1 día"
        : `Quedan ${duration}`;
}

function DeadlineAlertCard({
  alert,
  today,
  onStatusChange,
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
  const { status, evidence } = alert;
  const required = value === "atRisk" || value === "fulfilled";
  const remaining = daysLabel(
    alert.dueDate,
    today,
    status.source === "user" && status.value === "fulfilled",
  );
  const history = [...alert.escalations].sort((a, b) =>
    b.date.localeCompare(a.date),
  );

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
    if (inFlight.current) return;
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
    } catch {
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
            <h3
              id={`${uid}-title`}
              className="min-w-0 break-words text-base font-semibold"
            >
              {alert.title}
            </h3>
            <Badge
              variant="outline"
              className={severityToToken(alert.severity)}
            >
              Gravedad {SEVERITY_LABELS[alert.severity]}
            </Badge>
          </div>
          <dl className="grid items-start gap-3 rounded-md bg-muted/60 p-3 sm:grid-cols-2 sm:gap-4">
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
            <div>
              <dt className="text-xs font-medium text-muted-foreground">
                Estado del plazo
              </dt>
              <dd className="text-sm font-semibold" aria-live="polite">
                {status.source === "user"
                  ? USER_STATES[status.value]
                  : SOURCE_LABELS[status.source]}
                {status.source === "user" ? (
                  <span className="block text-xs font-normal text-muted-foreground">
                    Indicado por el usuario
                  </span>
                ) : null}
              </dd>
              {status.source === "user" && status.comment ? (
                <dd className="mt-1 break-words text-xs text-muted-foreground">
                  {status.comment}
                </dd>
              ) : null}
            </div>
          </dl>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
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
            {evidence ? (
              <a
                href={`#${evidenceId}`}
                className="inline-flex items-center gap-1.5 text-sm font-medium text-primary-text underline underline-offset-4"
              >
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
                      {label}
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
                      : "No se pudo guardar el estado. Inténtalo de nuevo."}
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
                Cláusula {evidence.clause} · Página {evidence.page}
              </figcaption>
              <blockquote className="break-words text-sm text-muted-foreground">
                «{evidence.quote}»
              </blockquote>
            </figure>
          ) : null}
        </div>
        <details className="border-t px-4 py-3 text-sm sm:px-5">
          <summary className="cursor-pointer font-medium">
            Historial de escalado
          </summary>
          {history.length ? (
            <ol className="mt-3 space-y-2 border-l pl-3 text-xs text-muted-foreground">
              {history.map((event) => (
                <li key={event.id} className="flex flex-wrap gap-x-3 gap-y-0.5">
                  <DateLabel value={event.date} />
                  <span>
                    De {SEVERITY_LABELS[event.from]} a{" "}
                    {SEVERITY_LABELS[event.to]}
                  </span>
                </li>
              ))}
            </ol>
          ) : (
            <p className="mt-2 text-xs text-muted-foreground">
              No hay cambios de gravedad registrados.
            </p>
          )}
        </details>
      </Card>
    </article>
  );
}

export function DeadlineAlerts({ alerts, today, onStatusChange }: Props) {
  const titleId = useId();
  if (!alerts.length) return null;
  return (
    <section aria-labelledby={titleId} className="space-y-3">
      <h2
        id={titleId}
        className="flex items-center gap-2 text-lg font-semibold tracking-tight"
      >
        <CalendarClock
          className="size-5 text-primary-text"
          aria-hidden="true"
        />{" "}
        Alertas de plazo
      </h2>
      <div className="grid gap-3 lg:grid-cols-2">
        {alerts.map((alert) => (
          <DeadlineAlertCard
            key={alert.id}
            alert={alert}
            today={today}
            onStatusChange={onStatusChange}
          />
        ))}
      </div>
    </section>
  );
}
