#!/usr/bin/env python3
"""Modelo reproducible de la secuencia copia de objetos + volcado de la base.

No habla con S3, ni con R2, ni con PostgreSQL: reproduce en memoria el orden de
los pasos que documenta `ops/backup/README.md` y dice, para cada escenario, qué
claves del snapshot acaban teniendo bytes en el destino. Sirve para fijar la
propiedad que importa (todo objeto referenciado por el volcado está copiado) y
para enseñar el agujero de un orden equivocado.

Uso: python3 ops/backup/tests/object-copy-model.py
Sale 0 si todos los escenarios se comportan como está documentado.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field


@dataclass
class Source:
    """Bucket de documentos: clave -> versiones vivas, más las borradas."""

    live: dict[str, bytes] = field(default_factory=dict)
    versions: dict[str, list[bytes]] = field(default_factory=dict)
    versioning: bool = False

    def put(self, key: str, payload: bytes) -> None:
        self.live[key] = payload
        self.versions.setdefault(key, []).append(payload)

    def delete(self, key: str) -> None:
        self.live.pop(key, None)

    def keys(self) -> list[str]:
        return sorted(self.live)

    def all_version_keys(self) -> list[str]:
        """Con versionado, los bytes de una clave borrada siguen ahí."""
        return sorted(self.versions)


@dataclass
class Destination:
    """Bucket de copias: clave -> versiones, cada una con su número y su instante."""

    objects: dict[str, list[tuple[int, float, bytes]]] = field(default_factory=dict)
    clock: float = 0.0

    def sync_from(self, source: Source, include_versions: bool = False) -> None:
        keys = source.all_version_keys() if include_versions else source.keys()
        for key in keys:
            payloads = source.versions.get(key) or []
            if not payloads:
                continue
            versions = self.objects.setdefault(key, [])
            latest = payloads[-1]
            if versions and versions[-1][2] == latest:
                continue
            self.clock += 1.0
            versions.append((len(versions) + 1, self.clock, latest))

    def at(self, key: str, moment: float) -> bytes | None:
        """La última versión anterior o igual a ``moment`` (la regla por hora)."""
        for version_id, captured_at, payload in reversed(self.objects.get(key, [])):
            if captured_at <= moment:
                return payload
        return None

    def by_manifest(self, key: str, version_id: int) -> bytes | None:
        for candidate, _captured_at, payload in self.objects.get(key, []):
            if candidate == version_id:
                return payload
        return None


def dump(source: Source, destination: Destination, name: str) -> set[str]:
    """Volcado de la base: referencia las claves vivas en ese instante."""
    return set(source.keys())


def manifest(destination: Destination, snapshot: set[str]) -> dict[str, int]:
    """Manifiesto del volcado: clave -> versionId que tiene en el destino ahora mismo."""
    return {
        key: destination.objects[key][-1][0]
        for key in sorted(snapshot)
        if destination.objects.get(key)
    }


def verify(snapshot: set[str], destination: Destination) -> list[str]:
    """Correspondencia completa: toda clave del snapshot tiene bytes en el destino."""
    return sorted(key for key in snapshot if not destination.objects.get(key))


def scenario_old_order() -> list[str]:
    """Volcado primero y sync después, con versionado solo en el destino."""
    source = Source()
    source.put("doc/A", b"A")
    source.put("doc/B", b"B")
    destination = Destination()
    snapshot = dump(source, destination, "old")
    source.delete("doc/A")            # borrado entre el volcado y el sync
    destination.sync_from(source)     # el versionado del destino no crea lo que nunca llegó
    return verify(snapshot, destination)


def scenario_copy_dump_copy() -> list[str]:
    """Copia, volcado y segunda pasada incremental: el orden corregido."""
    source = Source()
    source.put("doc/A", b"A")
    source.put("doc/B", b"B")
    destination = Destination()
    destination.sync_from(source)     # primera pasada, antes del volcado
    snapshot = dump(source, destination, "new")
    source.delete("doc/A")            # el borrado ya no importa: A se copió antes
    destination.sync_from(source)     # segunda pasada, después del volcado
    return verify(snapshot, destination)


def scenario_restore_by_dump_instant() -> list[str]:
    """Restaurar «la versión anterior o igual al volcado» con un objeto creado entre pasadas."""
    source = Source()
    destination = Destination()
    destination.sync_from(source)          # primera pasada: nada que copiar
    source.put("doc/C", b"C")
    snapshot = dump(source, destination, "instant")
    moment = destination.clock             # instante del volcado
    destination.sync_from(source)          # segunda pasada: C llega DESPUÉS del volcado
    return sorted(
        key for key in snapshot if destination.at(key, moment) is None
    )


def scenario_restore_by_manifest() -> list[str]:
    """Restaurar por el manifiesto del volcado: nombra la versión que sí existe."""
    source = Source()
    destination = Destination()
    destination.sync_from(source)
    source.put("doc/C", b"C")
    snapshot = dump(source, destination, "manifest")
    destination.sync_from(source)
    entries = manifest(destination, snapshot)
    return sorted(key for key in snapshot if destination.by_manifest(key, entries.get(key, 0)) is None)


def scenario_residual_window(versioning: bool) -> list[str]:
    """Objeto creado después de la primera pasada y borrado antes de la segunda."""
    source = Source(versioning=versioning)
    destination = Destination()
    destination.sync_from(source)     # primera pasada: el bucket todavía está vacío
    source.put("doc/C", b"C")
    snapshot = dump(source, destination, "window")
    source.delete("doc/C")
    destination.sync_from(source, include_versions=versioning)
    return verify(snapshot, destination)


def main() -> int:
    checks = [
        ("orden antiguo (volcado y sync después)", scenario_old_order(), ["doc/A"]),
        ("orden corregido (copia, volcado, copia)", scenario_copy_dump_copy(), []),
        ("restaurar por la hora del volcado", scenario_restore_by_dump_instant(), ["doc/C"]),
        ("restaurar por el manifiesto", scenario_restore_by_manifest(), []),
        ("ventana sin versionado en origen", scenario_residual_window(False), ["doc/C"]),
        ("ventana con versionado en origen", scenario_residual_window(True), []),
    ]
    failed = 0
    for name, missing, expected in checks:
        ok = missing == expected
        failed += 0 if ok else 1
        print(f"{'OK ' if ok else 'MAL'} {name}: missing={missing} esperado={expected}")
    print()
    print("Lectura: el versionado del destino no crea una versión que nunca llegó;")
    print("el orden copia -> volcado -> copia cubre el borrado entre volcado y copia;")
    print("y la ventana que queda solo la cierra el versionado del ORIGEN, o la")
    print("verificación, que falla la copia en vez de prometer una restauración completa.")
    print("La restauración va por el manifiesto del volcado, no por una hora: la")
    print("versión de un objeto copiado en la segunda pasada nace después del volcado.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
