/** Test Suite ID: JV1-DEADLINE-ALERTS-UI */
"use client";

import { useState } from "react";
import {
  DeadlineAlerts,
  type DeadlineAlert,
  type DeadlineStatusChange,
} from "./DeadlineAlerts";

// Synthetic fixtures only. Changes stay in memory and never call the real alerts API.
const AS_OF = "2026-12-20";
const FIXTURES: readonly DeadlineAlert[] = [
  {
    id: "mock-plan",
    title: "Entrega del plan de obra",
    dueDate: "2026-12-23",
    severity: "high",
    status: { source: "schedule" },
    escalations: [
      { id: "mock-plan-1", date: "2026-12-16", from: "low", to: "medium" },
      { id: "mock-plan-2", date: "2026-12-19", from: "medium", to: "high" },
    ],
    evidence: {
      clause: "8.2",
      page: 14,
      quote:
        "El contratista entregará el plan de obra el 23 de diciembre de 2026.",
    },
  },
  {
    id: "mock-acta",
    title: "Acta de replanteo",
    dueDate: "2026-12-18",
    severity: "critical",
    status: { source: "c2pro" },
    escalations: [
      { id: "mock-acta-1", date: "2026-12-19", from: "high", to: "critical" },
    ],
    evidence: {
      clause: "4.1",
      page: 9,
      quote:
        "El acta de replanteo deberá firmarse antes del cierre del 18 de diciembre de 2026.",
    },
  },
  {
    id: "mock-calidad",
    title: "Entrega del plan de calidad",
    dueDate: "2027-01-05",
    severity: "low",
    status: { source: "unvalidated" },
    escalations: [],
    evidence: {
      clause: "9.3",
      page: 18,
      quote: "El plan de calidad se entregará el 5 de enero de 2027.",
    },
  },
  {
    id: "mock-seguridad",
    title: "Entrega del plan de seguridad",
    dueDate: "2026-12-15",
    severity: "low",
    status: {
      source: "user",
      value: "fulfilled",
      comment: "Entrega confirmada en el acta.",
    },
    escalations: [],
    evidence: {
      clause: "6.3",
      page: 11,
      quote: "El plan de seguridad se entregará el 15 de diciembre de 2026.",
    },
  },
  {
    id: "mock-relativo",
    title: "Entrega del programa de pruebas",
    dueDate: null,
    severity: null,
    status: { source: "unvalidated" },
    unresolvedReason: "relative_to_event",
    evidence: {
      clause: "11.4",
      page: 21,
      quote:
        "El programa se entregará en los 30 días siguientes a la firma del acta.",
    },
  },
];

export function DeadlineAlertsPreview({
  mode = "alerts",
}: { mode?: "alerts" | "milestones" } = {}) {
  const [alerts, setAlerts] = useState(FIXTURES);

  async function updateStatus(id: string, change: DeadlineStatusChange) {
    setAlerts((items) =>
      items.map((item) =>
        item.id === id
          ? {
              ...item,
              status: { source: "user", ...change },
              forecastStatus:
                change.value === "atRisk"
                  ? "at_risk"
                  : change.value === "onTrack"
                    ? "on_track"
                    : null,
            }
          : item,
      ),
    );
  }

  return (
    <div className="space-y-3">
      <p
        className="rounded-md border bg-muted/40 px-3 py-2 text-xs text-muted-foreground"
        role="note"
      >
        Datos de ejemplo al 20 de diciembre de 2026. Los cambios son simulados y
        no se guardan.
      </p>
      <DeadlineAlerts
        alerts={alerts}
        today={AS_OF}
        mode={mode}
        onStatusChange={mode === "alerts" ? updateStatus : undefined}
      />
    </div>
  );
}
