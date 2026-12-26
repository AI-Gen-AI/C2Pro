"""ADR-025 / MASTER `project_controls.invariant = one_project_one_canonical_hierarchical_wbs`.

The project WBS is owned by Project Controls and persisted in ``wbs_nodes`` (the nested-set
hierarchy ADR-025 names as the backbone). Procurement, RACI, schedule/coherence and reporting
consume that WBS; they must not persist, read or reference a parallel hierarchy
(``procurement_wbs_items``, legacy ``wbs_items`` or an in-memory store).
"""

from __future__ import annotations

import ast
import importlib.util
import re
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa

SRC = Path(__file__).resolve().parents[3] / "src"
CANONICAL_TABLE = "wbs_nodes"
PARALLEL_TABLES = ("procurement_wbs_items", "wbs_items")

# The only modules allowed to name the parallel tables: their (legacy, write-blocked) ORM mapping.
LEGACY_MAPPING_MODULES = {
    "procurement/adapters/persistence/models.py",
}
_SQL_TABLE_REF = re.compile(
    r"\b(?:FROM|JOIN|INTO|UPDATE|TABLE)\s+(?:public\.)?(procurement_wbs_items|wbs_items)\b", re.IGNORECASE
)


def _python_sources() -> list[Path]:
    return [path for path in SRC.rglob("*.py") if "__pycache__" not in path.parts]


def _relative(path: Path) -> str:
    return path.relative_to(SRC).as_posix()


def test_no_runtime_sql_reads_or_writes_a_parallel_wbs_table() -> None:
    offenders = []
    for path in _python_sources():
        if _relative(path) in LEGACY_MAPPING_MODULES:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and _SQL_TABLE_REF.search(node.value):
                offenders.append(f"{_relative(path)}:{node.lineno}")
    assert offenders == []


def test_no_runtime_code_uses_the_legacy_procurement_wbs_mapping() -> None:
    offenders = []
    for path in _python_sources():
        if _relative(path) in LEGACY_MAPPING_MODULES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == "WBSItemORM":
                offenders.append(f"{_relative(path)}:{node.lineno}")
            elif isinstance(node, ast.alias) and node.name == "WBSItemORM":
                offenders.append(f"{_relative(path)}:import")
    assert sorted(set(offenders)) == []


def test_canonical_wbs_repository_is_backed_by_the_project_controls_wbs() -> None:
    from src.procurement.adapters.persistence import wbs_repository
    from src.wbs.adapters.persistence.models import WBSNodeORM

    assert WBSNodeORM.__tablename__ == CANONICAL_TABLE
    referenced = {
        node.id for node in ast.walk(ast.parse(Path(wbs_repository.__file__).read_text(encoding="utf-8")))
        if isinstance(node, ast.Name)
    }
    assert "WBSNodeORM" in referenced
    assert "WBSItemORM" not in referenced


@pytest.mark.parametrize(
    ("module", "orm_name"),
    [
        ("src.stakeholders.adapters.persistence.models", "StakeholderWBSRaciORM"),
        ("src.procurement.adapters.persistence.models", "BOMItemORM"),
    ],
)
def test_work_references_point_at_the_canonical_wbs(module: str, orm_name: str) -> None:
    orm = getattr(importlib.import_module(module), orm_name)
    foreign_keys = list(orm.__table__.c.wbs_item_id.foreign_keys)
    assert [fk.column.table.name for fk in foreign_keys] == [CANONICAL_TABLE]


class _RecordingSession:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, statement, params=None):  # noqa: ANN001 - SQLAlchemy-compatible fake
        self.statements.append(str(statement))

        class _Result:
            def fetchall(self_inner):  # noqa: N805
                return []

            def scalar_one(self_inner):  # noqa: N805 - no dated WBS rows
                return 0

        return _Result()


async def test_schedule_clauses_read_only_the_canonical_wbs() -> None:
    from src.coherence.schedule_clause_builder import build_schedule_clauses

    session = _RecordingSession()
    clauses = await build_schedule_clauses(session, uuid4(), uuid4())  # type: ignore[arg-type]

    assert clauses == []
    assert session.statements, "the schedule builder must query the canonical WBS"
    for statement in session.statements:
        assert re.search(rf"\bFROM\s+{CANONICAL_TABLE}\b", statement)
        assert not any(re.search(rf"\b{table}\b", statement) for table in PARALLEL_TABLES)


async def test_procurement_spend_is_derived_from_the_canonical_wbs() -> None:
    from src.procurement.adapters.persistence.budget_repository import SQLAlchemyBudgetRepository

    captured: list[str] = []

    class _Session:
        async def execute(self, statement, params=None):  # noqa: ANN001
            captured.append(str(statement.compile(dialect=sa.dialects.postgresql.dialect())))

            class _Result:
                def scalar(self_inner):  # noqa: N805
                    return 0

                def scalar_one_or_none(self_inner):  # noqa: N805
                    return 0

            return _Result()

    await SQLAlchemyBudgetRepository(_Session()).get_total_spent_by_project(uuid4(), uuid4())  # type: ignore[arg-type]

    assert captured and all(CANONICAL_TABLE in sql for sql in captured)
    assert not any(re.search(r"\bprocurement_wbs_items\b", sql) for sql in captured)


def test_no_shadow_wbs_implementation_remains() -> None:
    for module in (
        "src.wbs.adapters.persistence.in_memory_repository",
        "src.wbs.adapters.http.router",
    ):
        assert importlib.util.find_spec(module) is None, f"{module} is a shadow WBS implementation"


def test_every_mounted_wbs_route_persists_through_the_canonical_store() -> None:
    from fastapi.routing import APIRoute, iter_route_contexts

    from src.main import create_application

    # The PC-2a.1 governance router reads the canonical WBS's governance history (change sets,
    # immutable baselines); it is not a second WBS store and it may never write.
    governance = "src.wbs.adapters.http.governance_router"
    # PC-2a.2: the governed command router edits change sets (proposals, never live WBS) and its
    # approve command applies an approved baseline to the ONE canonical store through the
    # canonical repository (apply_governed_tree) -- it is not a second WBS store either.
    governed = "src.wbs.adapters.http.governed_change_router"
    # PC-2b.1: the Domain Profile catalog serves reviewed, advisory profile content -- no WBS rows at
    # all, no store -- and is read-only.
    profiles = "src.wbs.adapters.http.profile_catalog_router"
    # PC-2b.2: the intelligence router stores runs / items / human decisions -- never WBS rows -- and
    # applies a human's selection only into an existing DRAFT through the governed commands.
    intelligence = "src.wbs.adapters.http.intelligence_router"
    # PC-2b.3: the import router stores immutable WBS import sources -- never WBS rows -- and creates an
    # IMPORT_REVIEW DRAFT only through the governed commands, on an explicit human action.
    imports = "src.wbs.adapters.http.import_router"
    # ADR-037 preview and explicit staging into the existing governed candidate tree.
    proposals = "src.wbs.adapters.http.proposal_router"
    # Technical S7 audit, explicit canonical approval and readback share one bounded router.
    technical_reviews = "src.analysis.adapters.http.technical_wbs_review_router"
    # S7 Budget/Schedule links use the approved canonical WBS, explicit human decisions,
    # and durable project events; they cannot create or mutate a parallel hierarchy.
    structured_links = "src.analysis.adapters.http.structured_wbs_link_router"
    # ADR-037: the purchasing plan may change a package's link to an already approved WBS node.
    # This does not give the purchasing router authority to change WBS nodes or baselines.
    procurement_links = "src.procurement.adapters.http.package_plan_router"
    allowed_handlers = {"src.projects.adapters.http.router", "src.procurement.adapters.http.router", governance,
                        governed, profiles, intelligence, imports, proposals, technical_reviews, structured_links,
                        procurement_links}
    wbs_routes = {}
    for context in iter_route_contexts(create_application().routes):
        route = context.original_route
        if isinstance(route, APIRoute) and context.path_format and "wbs" in context.path_format.lower():
            wbs_routes[(tuple(sorted(context.methods or ())), context.path_format)] = route.endpoint.__module__
    assert wbs_routes, "the canonical WBS must be served"
    assert set(wbs_routes.values()) <= allowed_handlers
    assert {(methods, path) for (methods, path), module in wbs_routes.items() if module == procurement_links} == {
        (("PUT",), "/api/v1/projects/{project_id}/procurement-plan/packages/{package_id}/wbs-link"),
    }
    assert all(methods == ("GET",) for (methods, _), module in wbs_routes.items() if module in {governance, profiles})
    assert {path for (_, path), module in wbs_routes.items() if module == profiles} == {"/api/v1/wbs/profiles"}
    governed_routes = {path for (_, path), module in wbs_routes.items() if module == governed}
    level_limit = "/api/v1/projects/{project_id}/wbs-governance/level-limit"
    # ADR-037: the project level limit is a bounded setting, never a WBS row or a second store.
    assert {m for (m, p), mod in wbs_routes.items() if mod == governed and p == level_limit} == {("GET",), ("PUT",)}
    assert all(methods == ("POST",) for (methods, path), module in wbs_routes.items()
               if module == governed and path != level_limit)
    assert governed_routes and all(path.startswith("/api/v1/projects/{project_id}/wbs-governance/change-sets")
                                   for path in governed_routes - {level_limit})
    intelligence_routes = {path for (_, path), module in wbs_routes.items() if module == intelligence}
    assert intelligence_routes and all(path.startswith("/api/v1/projects/{project_id}/wbs-intelligence/runs")
                                       for path in intelligence_routes)
    import_routes = {path for (_, path), module in wbs_routes.items() if module == imports}
    assert import_routes and all(path.startswith("/api/v1/projects/{project_id}/wbs-imports") for path in import_routes)
    assert {(methods, path) for (methods, path), module in wbs_routes.items() if module == proposals} == {
        (("POST",), "/api/v1/projects/{project_id}/wbs-proposals/preview"),
        (("POST",), "/api/v1/projects/{project_id}/wbs-proposals/candidates"),
    }
    # Review remains audit-only. Canonical approval is a separate explicit POST;
    # its GET only reads persisted approvals and must never grant authority itself.
    technical_routes = {(methods, path) for (methods, path), module in wbs_routes.items()
                        if module == technical_reviews}
    review_path = "/api/v1/projects/{project_id}/technical-wbs/reviews"
    canonical_path = "/api/v1/projects/{project_id}/technical-wbs/canonical-links"
    assert technical_routes == {
        (("GET",), review_path),
        (("POST",), review_path),
        (("GET",), canonical_path),
        (("POST",), canonical_path),
    }
    from src.analysis.adapters.http.technical_wbs_review_router import (
        approve_canonical_technical_wbs_link,
        list_canonical_technical_wbs_links,
        list_technical_wbs_reviews,
        record_technical_wbs_review,
    )

    assert wbs_routes[(("GET",), review_path)] == list_technical_wbs_reviews.__module__
    assert wbs_routes[(("POST",), review_path)] == record_technical_wbs_review.__module__
    assert wbs_routes[(("GET",), canonical_path)] == list_canonical_technical_wbs_links.__module__
    assert wbs_routes[(("POST",), canonical_path)] == approve_canonical_technical_wbs_link.__module__

    # The two structured-link routes are a bounded pair: GET reads durable
    # decisions and POST requires an explicit Clerk-bound human approval.
    structured_path = "/api/v1/projects/{project_id}/structured-wbs/canonical-links"
    structured_routes = {
        (methods, path) for (methods, path), module in wbs_routes.items()
        if module == structured_links
    }
    assert structured_routes == {
        (("GET",), structured_path),
        (("POST",), structured_path),
    }
    from src.analysis.adapters.http.structured_wbs_link_router import (
        approve_structured_wbs_link,
        list_structured_wbs_links,
    )

    assert wbs_routes[(("GET",), structured_path)] == list_structured_wbs_links.__module__
    assert wbs_routes[(("POST",), structured_path)] == approve_structured_wbs_link.__module__

    # Keep this allowlist conditional on canonical authority and durable human
    # consent. A new route that writes WBS nodes directly must fail this test.
    import inspect

    from src.analysis.application.canonical_structured_wbs_links import (
        ApproveStructuredWBSLinkService,
        ReadStructuredWBSLinksService,
    )

    approval_source = inspect.getsource(ApproveStructuredWBSLinkService.execute)
    readback_source = inspect.getsource(ReadStructuredWBSLinksService.list)
    assert "require_linkable_wbs_nodes(" in approval_source
    assert "expected_wbs_baseline_id" in approval_source
    assert "require_locked_trusted_artifact(" in approval_source
    assert "authenticated human approver required" in approval_source
    assert "approval != APPROVAL" in approval_source
    assert "SqlAlchemyProjectEventRepository(self.session).append(event)" in approval_source
    assert "WBSGovernanceRepository(self.session).authority(" in readback_source
    assert "WBSBaselineNodeORM" in readback_source
    for source in (approval_source, readback_source):
        assert not any(
            forbidden in source for forbidden in (
                "procurement_wbs_items", "wbs_items", "INSERT INTO wbs_nodes",
                "UPDATE wbs_nodes", "insert(WBSNodeORM", "update(WBSNodeORM",
                "delete(WBSNodeORM",
            )
        )



def test_wbs_import_never_writes_wbs_except_through_the_governed_draft_commands() -> None:
    """PC-2b.3: an import writes no WBS rows; its DRAFT is built only by the governed ADD commands."""
    import src.wbs.adapters.http.import_router as router
    import src.wbs.imports.service as service

    source = Path(service.__file__).read_text(encoding="utf-8") + Path(router.__file__).read_text(encoding="utf-8")
    assert "governed.execute_add_sequence(" in source and "governed.create_change_set(" in source
    for forbidden in ("WBSNodeORM", "apply_governed_tree", "insert(WBSChangeSetNodeORM", "update(WBSChangeSetNodeORM",
                      "INSERT INTO wbs_", "UPDATE wbs_", ".submit(", ".approve(", ".reject(", "WBSBaselineORM(",
                      "WBSChangeSetNodeORM("):
        assert forbidden not in source, forbidden


def test_wbs_intelligence_never_writes_wbs_except_through_the_governed_draft_commands() -> None:
    """PC-2b.2: no second writer -- only ``WBSGovernedChangeService.execute`` on an existing DRAFT."""
    import src.wbs.adapters.http.intelligence_router as router
    import src.wbs.intelligence.application.service as service

    source = Path(service.__file__).read_text(encoding="utf-8") + Path(router.__file__).read_text(encoding="utf-8")
    assert "governed.execute(" in source
    for forbidden in ("WBSNodeORM", "apply_governed_tree", "insert(WBSChangeSetNodeORM", "update(WBSChangeSetNodeORM",
                      "INSERT INTO wbs_", "UPDATE wbs_", "create_change_set(", ".submit(", ".approve(", ".reject(",
                      "WBSBaselineORM("):
        assert forbidden not in source, forbidden


def test_the_governed_apply_is_the_only_new_canonical_wbs_writer() -> None:
    """Only the canonical repository writes wbs_nodes; the governed service goes through it."""
    import src.wbs.application.governed_change_service as service

    source = Path(service.__file__).read_text(encoding="utf-8")
    assert "apply_governed_tree" in source
    assert "insert(WBSNodeORM" not in source and "delete(WBSNodeORM" not in source
    assert "update(WBSNodeORM" not in source and "INSERT INTO wbs_nodes" not in source


@pytest.mark.asyncio
async def test_procurement_reassign_changes_only_the_package_link_to_the_approved_wbs() -> None:
    from src.procurement.adapters.persistence.package_plan_repository import PackagePlanRepository

    class RecordingSession:
        def __init__(self) -> None:
            self.commands: list[tuple[str, dict]] = []

        async def execute(self, statement, params):
            self.commands.append((str(statement), params))

        async def scalar(self, statement, params):
            self.commands.append((str(statement), params))
            return params["package"]

    session = RecordingSession()
    tenant, project, package, old_node, new_node, baseline = (uuid4() for _ in range(6))
    repo = PackagePlanRepository(session, tenant, project)  # type: ignore[arg-type]
    assert await repo.reassign(package, expected_node_id=old_node, expected_baseline_id=baseline, new_node_id=new_node)
    assert len(session.commands) == 2
    lock, command = session.commands
    assert "FOR KEY SHARE" in lock[0] and lock[1] == {"tenant": tenant, "project": project}
    sql, params = command
    assert re.findall(r"\b(?:UPDATE|INSERT INTO|DELETE FROM)\s+(\w+)", sql, re.IGNORECASE) == ["procurement_packages"]
    assert "FROM wbs_baselines WHERE tenant_id=:tenant AND project_id=:project" in sql
    assert "wbs_node_id=:expected" in sql and "tenant_id=:tenant AND project_id=:project" in sql
    assert params == {"tenant": tenant, "project": project, "package": package, "target": new_node,
                      "expected": old_node, "baseline": baseline}
