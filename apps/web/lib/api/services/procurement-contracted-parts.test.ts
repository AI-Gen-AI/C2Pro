/**
 * La lectura de partidas contratadas: la ruta, el proyecto y lo que llega.
 *
 * Se prueba contra el cliente HTTP real, espiando su petición: lo que importa aquí es qué
 * ruta se pide y que la pantalla reciba una lista, nunca una inventada.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiClient } from "@/lib/api/client";
import {
  contractedPartsQueryKey,
  readContractedParts,
} from "@/lib/api/services/procurement-contracted-parts";

describe("partidas contratadas del proyecto", () => {
  const request = vi.spyOn(apiClient, "request");

  beforeEach(() => {
    // `mockReset` sobre un espía devuelve la implementación original (la petición real), así que
    // se vuelve a tapar aquí: ninguna prueba de este fichero sale a la red.
    request.mockReset();
    request.mockResolvedValue({ data: {} } as never);
  });

  it("pide la ruta del plan de compras del proyecto", async () => {
    request.mockResolvedValueOnce({
      data: { parts: [{ item_code: "3.2", description: "Estructura", amount: "1000.00", currency: "EUR" }] },
    } as never);

    await expect(readContractedParts("proj-1")).resolves.toEqual([
      { item_code: "3.2", description: "Estructura", amount: "1000.00", currency: "EUR" },
    ]);
    expect(request).toHaveBeenCalledWith(
      expect.objectContaining({
        url: "/projects/proj-1/procurement-plan/contracted-parts",
        method: "GET",
      }),
    );
  });

  it("sin partidas devuelve una lista vacía, no un dato inventado", async () => {
    request.mockResolvedValueOnce({ data: {} } as never);
    await expect(readContractedParts("proj-1")).resolves.toEqual([]);
  });

  it("cada proyecto tiene su propia lista: la clave lleva el proyecto", () => {
    expect(contractedPartsQueryKey("proj-1")).not.toEqual(contractedPartsQueryKey("proj-2"));
  });
});
