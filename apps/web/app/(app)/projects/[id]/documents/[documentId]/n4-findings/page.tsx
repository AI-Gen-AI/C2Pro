"use client";

/**
 * Resultados parciales: a run that ended incomplete (e.g. the AI did not examine every section). Read-only: nothing
 * was saved as an alert, so there is nothing to confirm or dismiss. Rows are the same risk register used everywhere.
 */
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { RiskRegister } from "@/components/features/pilot/RiskRegister";
import { apiClient } from "@/lib/api/client";
import {
  checkedCoverage,
  n4ToFinding,
  uncoveredSectionsEs,
  type N4Coverage,
  type N4Finding,
} from "@/lib/pilot-review/n4-partial";

type N4Result = {
  status: string;
  run_id?: string;
  document_revision_id?: string;
  total_findings: number | null;
  findings: N4Finding[];
  coverage: N4Coverage | null;
};

const PAGE_SIZE = 100;

export default function N4FindingsPage() {
  const { id: projectId, documentId } = useParams<{ id: string; documentId: string }>();
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<N4Result | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(false);
    setData(null);
    apiClient.get<N4Result>(
      "/projects/" + projectId + "/documents/" + documentId + "/n4-findings",
      { params: { offset, limit: PAGE_SIZE } },
    ).then((response) => { if (active) setData(response.data); })
      .catch(() => { if (active) { setData(null); setError(true); } })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [projectId, documentId, offset]);

  const coverage = checkedCoverage(data);
  const missing = uncoveredSectionsEs(coverage);
  const findings = useMemo(() => (data?.findings ?? []).map(n4ToFinding), [data]);

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6" data-testid="n4-findings-view">
      <Link href={"/projects/" + projectId + "/documents"} className="text-sm underline">
        Volver a Documentos
      </Link>
      <h1 className="text-2xl font-semibold">Hallazgos parciales del contrato</h1>

      {loading ? (
        <p role="status">Cargando los hallazgos parciales…</p>
      ) : error ? (
        <p role="alert">
          No se pueden mostrar los hallazgos: no están disponibles, el documento tiene una versión más reciente o no tienes acceso.
        </p>
      ) : data?.status === "RESULTS_NOT_AVAILABLE" ? (
        <p data-testid="n4-not-run">
          No hay resultados del análisis. Esto no significa que no haya riesgos: el documento sigue sin evaluar.
        </p>
      ) : data ? (
        <>
          <section className="space-y-2 rounded-lg border border-warning/40 bg-warning/10 p-4" role="alert"
            data-testid="n4-coverage" aria-label="Análisis incompleto">
            <p className="font-semibold" data-testid="n4-banner">
              Análisis incompleto: la IA no revisó todas las secciones del contrato. Estos hallazgos son parciales y no se han guardado como alertas.
            </p>
            {coverage ? (
              <p className="text-sm" data-testid="n4-coverage-counts">
                {coverage.examined} de {coverage.total} secciones revisadas por la IA.
              </p>
            ) : (
              <p className="text-sm" data-testid="n4-coverage-unknown">
                No se puede determinar qué secciones se revisaron: falta o es incoherente el inventario del análisis.
              </p>
            )}
            {missing.length > 0 ? (
              <div className="text-sm" data-testid="n4-unresolved">
                <p className="font-medium">Secciones sin revisar:</p>
                <ul className="list-disc pl-5">
                  {missing.map((line) => <li key={line}>{line}</li>)}
                </ul>
              </div>
            ) : null}
            <p className="text-xs text-muted-foreground">
              Ausencia de hallazgos en una sección no significa ausencia de riesgo. Son propuestas de la IA, no riesgos confirmados.
            </p>
          </section>

          <section className="space-y-3" aria-label="Hallazgos parciales">
            <h2 className="text-lg font-medium" data-testid="n4-total">
              {data.total_findings === null ? "Hallazgos parciales" : `${data.total_findings} hallazgos parciales`}
            </h2>
            <RiskRegister projectId={projectId} findings={findings} documentId={documentId} readOnly
              emptyMessage="Sin hallazgos en esta página. El análisis no certifica que no haya riesgos."
              testId="n4-risk-register" />
          </section>

          <nav className="flex justify-between gap-4" aria-label="Páginas de hallazgos">
            <Button variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
              Anterior
            </Button>
            <Button variant="outline" disabled={data.total_findings === null || offset + PAGE_SIZE >= data.total_findings}
              onClick={() => setOffset(offset + PAGE_SIZE)}>
              Siguiente
            </Button>
          </nav>
        </>
      ) : null}
    </div>
  );
}
