/**
 * Partidas contratadas del proyecto, para el selector del editor de importes.
 *
 * La ruta nace en esta rama (`GET /projects/{id}/procurement-plan/contracted-parts`) y su
 * cliente generado llegará con la próxima regeneración del contrato; hasta entonces se pide
 * con el mismo cliente HTTP que usa el generado, sin tocar `lib/api/generated`, que es de
 * Orval. Cuando el contrato se regenere, esta lectura se cambia por su hook generado.
 */

import { orvalApiClient } from "@/lib/api/client";

export type ContractedPart = {
  item_code: string;
  description?: string | null;
  /** Importe con dos decimales, como el resto del plan: `"1000.00"`. */
  amount: string;
  currency: string;
};

type ContractedPartsResponse = {
  parts?: ContractedPart[] | null;
};

export const contractedPartsQueryKey = (projectId: string) =>
  ["procurement-plan-contracted-parts", projectId] as const;

export async function readContractedParts(
  projectId: string,
  signal?: AbortSignal,
): Promise<ContractedPart[]> {
  const body = await orvalApiClient<ContractedPartsResponse>({
    url: `/api/v1/projects/${projectId}/procurement-plan/contracted-parts`,
    method: "GET",
    signal,
  });
  return body?.parts ?? [];
}
