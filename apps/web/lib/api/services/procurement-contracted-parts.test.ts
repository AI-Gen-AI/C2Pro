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
  linkContractedPart,
  packageContractedPartsQueryKey,
  readContractedParts,
  readPackageContractedParts,
  unlinkContractedPart,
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

  it("lee las del paquete por su ruta y le pasa la señal de cancelación", async () => {
    const controller = new AbortController();
    const partida = {
      item_code: "3.2",
      description: null,
      amount: "1000.00",
      currency: "EUR",
    };
    request.mockResolvedValueOnce({ data: { parts: [partida] } } as never);

    await expect(readPackageContractedParts("proj-1", "pkg-1", controller.signal)).resolves.toEqual([
      partida,
    ]);
    expect(request).toHaveBeenCalledWith(
      expect.objectContaining({
        url: "/projects/proj-1/procurement-plan/packages/pkg-1/contracted-parts",
        method: "GET",
        signal: controller.signal,
      }),
    );
  });

  it("sin partidas en el paquete devuelve una lista vacía", async () => {
    request.mockResolvedValueOnce({ data: { parts: null } } as never);
    await expect(readPackageContractedParts("proj-1", "pkg-1")).resolves.toEqual([]);
  });

  it("enlaza la partida y devuelve las que quedan colgando del paquete", async () => {
    const partida = {
      item_code: "3.2",
      description: null,
      amount: "1000.00",
      currency: "EUR",
    };
    request.mockResolvedValueOnce({ data: { parts: [partida] } } as never);

    await expect(linkContractedPart("proj-1", "pkg-1", "3.2")).resolves.toEqual([partida]);
    expect(request).toHaveBeenCalledWith(
      expect.objectContaining({
        url: "/projects/proj-1/procurement-plan/packages/pkg-1/contracted-parts",
        method: "POST",
        data: { item_code: "3.2" },
      }),
    );
  });

  it("si el enlace no devuelve cuerpo, la lista queda vacía y no se inventa nada", async () => {
    request.mockResolvedValueOnce({ data: undefined } as never);
    await expect(linkContractedPart("proj-1", "pkg-1", "3.2")).resolves.toEqual([]);
  });

  it("desenlaza la partida con su código escapado en la ruta", async () => {
    request.mockResolvedValueOnce({ data: undefined } as never);

    await expect(unlinkContractedPart("proj-1", "pkg-1", "3/2")).resolves.toBeUndefined();
    expect(request).toHaveBeenCalledWith(
      expect.objectContaining({
        url: "/projects/proj-1/procurement-plan/packages/pkg-1/contracted-parts/3%2F2",
        method: "DELETE",
      }),
    );
  });

  it("cada paquete tiene su propia lista: la clave lleva proyecto y paquete", () => {
    expect(packageContractedPartsQueryKey("proj-1", "pkg-1")).not.toEqual(
      packageContractedPartsQueryKey("proj-1", "pkg-2"),
    );
  });
});
