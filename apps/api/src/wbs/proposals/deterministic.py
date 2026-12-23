"""Source-backed, repeatable initial decomposition. Categories are data, not nodes on their own."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from types import MappingProxyType

from src.wbs.proposals.contracts import (
    MAX_PROPOSAL_NODES,
    ProposalContext,
    ProposalRejected,
    SourceRow,
    WBSInitialProposal,
    WBSProposedNode,
    validate_proposal,
)


@dataclass(frozen=True)
class Category:
    label: str
    cues: tuple[str, ...]


PROFILES = MappingProxyType({
    "epc": (
        Category("Ingeniería", ("ingenieria", "diseno", "design", "engineering")),
        Category("Suministros", ("suministro", "compra", "procurement", "supply", "fabricacion")),
        Category("Obra y montaje", ("montaje", "obra", "estructura", "installation", "construction", "erection")),
        Category("Puesta en marcha", ("puesta en marcha", "commissioning", "puesta en servicio")),
    ),
    "software": (
        Category("Identidad y acceso", ("autenticacion", "sso", "login", "identity", "access", "acceso")),
        Category("Datos e integraciones", ("migracion", "migration", "api", "integracion", "integration", "datos")),
        Category("Informes y experiencia", ("informe", "report", "dashboard", "interfaz", "panel")),
        Category("Operación y servicio", ("sla", "monitorizacion", "soporte", "support", "deploy", "despliegue")),
    ),
})


def _key(label: str) -> str:
    normalized = unicodedata.normalize("NFKD", label.casefold())
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in normalized if not unicodedata.combining(c))))


def _category(key: str, rules: tuple[Category, ...]) -> int:
    matches = [i for i, rule in enumerate(rules) if any(f" {cue} " in f" {key} " for cue in rule.cues)]
    return matches[0] if len(matches) == 1 else len(rules)


def _order(row: SourceRow) -> tuple[str, str, str, str, str]:
    return (row.origin.family, row.origin.locator, row.label, str(row.origin.document_id), str(row.origin.revision_id))


class DeterministicProposalProvider:
    async def propose(self, context: ProposalContext) -> WBSInitialProposal:
        rules = PROFILES.get(context.profile)
        if rules is None:
            raise ProposalRejected("WBS_PROPOSAL_UNSUPPORTED_PROFILE")
        if {row.origin.family for row in context.rows} != {"schedule", "budget"}:
            raise ProposalRejected("WBS_PROPOSAL_APPROVED_SOURCES_REQUIRED")
        groups: dict[int, list[tuple[str, SourceRow]]] = defaultdict(list)
        labels: Counter[str] = Counter()
        for row in sorted(context.rows, key=_order):
            key = _key(row.label)
            if not key or key.replace(" ", "").isdigit():
                # A locator is not an executable scope. Do not invent scope for that row.
                raise ProposalRejected("WBS_PROPOSAL_SOURCE_SCOPE_UNAVAILABLE")
            labels[key] += 1
            groups[_category(key, rules)].append((key, row))

        count = sum(map(len, groups.values())) + (len(groups) if context.max_levels > 1 else 0)
        if count > MAX_PROPOSAL_NODES:
            raise ProposalRejected("WBS_PROPOSAL_NODE_LIMIT")

        nodes: list[WBSProposedNode] = []
        for index, packages in sorted(groups.items()):
            parent_ref = None
            if context.max_levels > 1:
                parent_ref = f"group-{index + 1}"
                nodes.append(WBSProposedNode(
                    ref=parent_ref,
                    name=rules[index].label if index < len(rules) else "Alcance por clasificar",
                    work_package=False,
                    rationale=("Agrupación por coincidencia con el perfil elegido." if index < len(rules)
                               else "El perfil no identifica una categoría inequívoca para estas fuentes."),
                    origins=tuple(dict.fromkeys(row.origin for _, row in packages)),
                ))
            for position, (key, row) in enumerate(sorted(packages, key=lambda item: (item[0], _order(item[1])))):
                # Different approved rows are separate candidates until a human reconciles their scope.
                rationale = (
                    "Coincidencia textual sugerida; la equivalencia de alcance no está acreditada. "
                    "Revisar las filas por separado."
                    if labels[key] > 1 else
                    "Alcance de una fuente aprobada; revisar su alcance ejecutable y contratable."
                )
                nodes.append(WBSProposedNode(
                    ref=f"package-{index + 1}-{position + 1}",
                    parent_ref=parent_ref,
                    name=" ".join(row.label.split())[:255],
                    work_package=True,
                    rationale=rationale,
                    origins=(row.origin,),
                ))
        result = WBSInitialProposal(provider="deterministic", profile=context.profile, nodes=tuple(nodes))
        validate_proposal(result, context)
        return result
