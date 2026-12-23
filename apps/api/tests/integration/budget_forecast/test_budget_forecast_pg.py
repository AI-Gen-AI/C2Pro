"""Exercise real migrated PostgreSQL, RLS, immutable source storage and HTTP serialization."""

import hashlib
import json
import os
from datetime import UTC, datetime
from decimal import Decimal
from io import BytesIO
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine

from src.budget_forecast.bc3_ingestion import stage_parsed_bc3_budget
from src.budget_forecast.router import get_budget_source_storage, router
from src.core.auth.dependencies import get_current_user
from src.core.auth.models import User, UserRole
from src.core.database import get_session
from src.core.handlers import register_exception_handlers
from src.core.security import get_current_tenant_id, get_current_user_id_with_bearer
from src.documents.adapters.storage.local_file_storage_service import LocalFileStorageService
from src.documents.domain.storage_keys import revision_object_key
from src.temporal.domain.document_revision import DocumentRevision

pytestmark = [pytest.mark.integration, pytest.mark.alembic_schema]
_TABLES = ("budget_forecast_sources", "budget_forecast_lines", "budget_forecast_bc3_lines")


@pytest_asyncio.fixture
async def pg():
    dsn = os.getenv("C2PRO_BUDGET_FORECAST_TEST_DSN")
    if not dsn:
        if os.getenv("C2PRO_REQUIRE_BUDGET_FORECAST_TEST_DSN") == "1":
            pytest.fail("C2PRO_BUDGET_FORECAST_TEST_DSN is required")
        pytest.skip("Set C2PRO_BUDGET_FORECAST_TEST_DSN to an Alembic-migrated test database")
    dsn = dsn.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(dsn)
    # A failed test leaves no fixture data or temporary PostgreSQL roles behind.
    try:
        async with engine.connect() as db:
            tx = await db.begin()
            role = f"budget_test_{uuid4().hex}"
            try:
                await db.execute(text(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOBYPASSRLS"))
                await db.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
                await db.execute(
                    text(
                        f"GRANT SELECT ON projects, documents, document_revisions, project_events TO {role}"
                    )
                )
                await db.execute(
                    text(f"GRANT SELECT, INSERT, DELETE, UPDATE ON {', '.join(_TABLES)} TO {role}")
                )
                yield db, role
            finally:
                await tx.rollback()
    finally:
        await engine.dispose()


async def actor_context(db: AsyncConnection, role: str, tenant: UUID | None) -> None:
    await db.execute(text(f"SET LOCAL ROLE {role}"))
    if tenant is not None:
        await db.execute(
            text("SELECT set_config('app.current_tenant', :tenant, true)"), {"tenant": str(tenant)}
        )
    else:
        await db.execute(text("RESET app.current_tenant"))


async def tenant_and_project(db: AsyncConnection, tenant: UUID | None = None) -> tuple[UUID, UUID]:
    if tenant is None:
        tenant = uuid4()
        await db.execute(
            text(
                "INSERT INTO tenants (id, name, slug, subscription_plan) VALUES (:t, 'Budget test', :s, 'free')"
            ),
            {"t": tenant, "s": tenant.hex},
        )
    project = uuid4()
    await db.execute(
        text(
            "INSERT INTO projects (id, tenant_id, name, project_type, status) VALUES (:p, :t, 'Budget test', 'construction', 'draft')"
        ),
        {"p": project, "t": tenant},
    )
    return tenant, project


def workbook(currency: str, amount: str, *, invalid: bool = False, partial: bool = False) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Partidas"
    sheet.append(["Código", "Descripción", "Moneda", "Importe"])
    sheet.append(["A.01", "Hormigón", currency, "=1+1" if invalid else amount])
    if partial:
        sheet.append(["A.02", "Muros", currency, "=1+1"])
        hidden = book.create_sheet("Acabados")
        hidden.append(["Código", "Descripción", "Moneda", "Importe"])
        hidden.append(["A.03", "Pintura", currency, 15])
        hidden.sheet_state = "hidden"
    out = BytesIO()
    book.save(out)
    book.close()
    return out.getvalue()


async def upload_revision(
    db: AsyncConnection,
    storage: LocalFileStorageService,
    tenant: UUID,
    project: UUID,
    name: str,
    data: bytes,
    *,
    parent: DocumentRevision | None = None,
) -> DocumentRevision:
    now = datetime.now(UTC).replace(tzinfo=None)
    digest = hashlib.sha256(data).hexdigest()
    document = parent.document_id if parent else uuid4()
    key = revision_object_key(
        tenant_id=tenant, project_id=project, document_id=document, blob_hash=digest, filename=name
    )
    await storage.upload_bytes(data, key)
    params = {
        "t": tenant,
        "p": project,
        "d": document,
        "f": name,
        "h": digest,
        "k": key,
        "now": now,
    }
    if parent:
        await db.execute(
            text("UPDATE document_revisions SET valid_to = :now WHERE revision_id = :r"),
            {**params, "r": parent.revision_id},
        )
        await db.execute(
            text("UPDATE documents SET filename = :f, file_hash = :h WHERE id = :d"), params
        )
    else:
        await db.execute(
            text(
                "INSERT INTO documents (id, tenant_id, project_id, document_type, filename, file_hash) VALUES (:d, :t, :p, 'budget', :f, :h)"
            ),
            params,
        )
    rev = DocumentRevision(
        revision_id=uuid4(),
        tenant_id=tenant,
        project_id=project,
        document_id=document,
        rev_no=1 if parent is None else parent.rev_no + 1,
        parent_revision_id=parent.revision_id if parent else None,
        blob_hash=digest,
        blob_key=key,
        created_at=now,
        valid_from=now,
    )
    await db.execute(
        text("""
        INSERT INTO document_revisions
          (revision_id, document_id, project_id, tenant_id, rev_no, parent_revision_id, blob_hash, blob_key, valid_from)
        VALUES (:r, :d, :p, :t, :n, :parent, :h, :k, :now)
    """),
        {**params, "r": rev.revision_id, "n": rev.rev_no, "parent": rev.parent_revision_id},
    )
    await db.execute(
        text("""
        INSERT INTO project_events (event_id, project_id, tenant_id, event_type, source_revision_id, payload, occurred_at)
        VALUES (:event, :p, :t, 'revision.ingested', :r, CAST(:payload AS jsonb), :now)
    """),
        {
            **params,
            "r": rev.revision_id,
            "event": uuid4(),
            "payload": json.dumps(
                {"filename": name, "document_id": str(document), "blob_hash": digest}
            ),
        },
    )
    return rev


def api(db, role: str, storage: LocalFileStorageService):
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix="/api/v1")

    def tenant(request: Request) -> UUID:
        return UUID(request.headers["X-Test-Tenant"])

    async def auth(request: Request) -> User:
        return User(
            id=uuid4(),
            tenant_id=tenant(request),
            is_active=True,
            role=(
                UserRole.VIEWER if request.headers.get("X-Test-Role") == "viewer" else UserRole.USER
            ),
        )

    async def authed_session(request: Request):
        async with AsyncSession(bind=db, join_transaction_mode="create_savepoint") as session:
            try:
                await session.execute(text(f"SET LOCAL ROLE {role}"))
                await session.execute(
                    text("SELECT set_config('app.current_tenant', :tenant, true)"),
                    {"tenant": str(tenant(request))},
                )
                yield session
                await session.commit()
            except BaseException:
                await session.rollback()
                raise
            finally:
                await db.execute(text("RESET ROLE"))
                await db.execute(text("RESET app.current_tenant"))

    app.dependency_overrides.update(
        {
            get_current_tenant_id: tenant,
            get_current_user_id_with_bearer: lambda: uuid4(),
            get_current_user: auth,
            get_session: authed_session,
            get_budget_source_storage: lambda: storage,
        }
    )
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def source(revision: DocumentRevision) -> dict[str, str]:
    return {"document_id": str(revision.document_id), "revision_id": str(revision.revision_id)}


def endpoint(project: UUID, suffix: str = "summary") -> str:
    return f"/api/v1/projects/{project}/budget/{suffix}"


@pytest.mark.asyncio
async def test_budget_summary_replaces_forecast_not_contracted_and_refuses_currency_mismatch(
    pg, tmp_path
) -> None:
    db, role = pg
    storage = LocalFileStorageService(base_dir=tmp_path)
    tenant, project = await tenant_and_project(db)
    _, foreign = await tenant_and_project(db)
    _, same_tenant_other_project = await tenant_and_project(db, tenant)
    signed = await upload_revision(
        db, storage, tenant, project, "contratado.xlsx", workbook("EUR", "105.50")
    )
    forecast_v2 = await upload_revision(
        db, storage, tenant, project, "revision-2.xlsx", workbook("EUR", "125.05"), parent=signed
    )
    forecast_v3 = await upload_revision(
        db, storage, tenant, project, "revision-3.xlsx", workbook("USD", "140"), parent=forecast_v2
    )
    bad = await upload_revision(
        db,
        storage,
        tenant,
        project,
        "mal.xlsx",
        workbook("EUR", "151", invalid=True),
        parent=forecast_v3,
    )
    headers = {"X-Test-Tenant": str(tenant)}
    async with api(db, role, storage) as client:
        empty = await client.get(endpoint(project), headers=headers)
        assert empty.status_code == 200 and empty.json()["status"] == "not_comparable"
        assert empty.json()["reason"] == "missing_both_sources"
        assert (await client.get(endpoint(foreign), headers=headers)).status_code == 404
        assert (
            await client.put(
                endpoint(same_tenant_other_project, "sources/forecast"),
                json=source(forecast_v2),
                headers=headers,
            )
        ).status_code == 404
        assert (
            await client.put(
                endpoint(project, "sources/contracted"),
                json=source(signed),
                headers={**headers, "X-Test-Role": "viewer"},
            )
        ).status_code == 403
        selected = await client.put(
            endpoint(project, "sources/contracted"), json=source(signed), headers=headers
        )
        assert selected.status_code == 200, selected.text
        assert selected.json()["reason"] == "missing_forecast"
        written = await client.put(
            endpoint(project, "sources/forecast"), json=source(forecast_v2), headers=headers
        )
        assert written.status_code == 200, written.text
        summary = (await client.get(endpoint(project), headers=headers)).json()
        assert summary == written.json() and summary["status"] == "comparable"
        assert Decimal(summary["deviation"]["amount"]) == Decimal("19.55")
        assert summary["deviation"]["percentage"] == "18.53"
        item = summary["top_deviations"][0]
        assert item["contracted_evidence"] == {
            **source(signed),
            "file": "contratado.xlsx",
            "format": "xlsx",
            "sheet": "Partidas",
            "cell": "D2",
            "locator": "Partidas!D2",
        }
        assert item["forecast_evidence"]["revision_id"] == str(forecast_v2.revision_id)
        assert item["forecast_evidence"]["file"] == "revision-2.xlsx"
        mixed = await client.put(
            endpoint(project, "sources/forecast"), json=source(forecast_v3), headers=headers
        )
        assert mixed.status_code == 200, mixed.text
        assert (
            mixed.json()["status"] == "not_comparable"
            and mixed.json()["reason"] == "currency_mismatch"
        )
        assert mixed.json()["deviation"] is None and mixed.json()["top_deviations"] == []
        assert mixed.json()["contracted"]["total"]["currency"] == "EUR"
        assert mixed.json()["forecast"]["total"]["currency"] == "USD"
        invalid = await client.put(
            endpoint(project, "sources/forecast"), json=source(bad), headers=headers
        )
        assert invalid.status_code == 200, invalid.text
        data = invalid.json()
        assert data["status"] == "not_comparable" and data["reason"] == "no_forecast_total"
        assert data["forecast"]["source"]["file"] == "mal.xlsx"
        assert data["forecast"]["is_partial"] is True
        assert data["contracted"]["is_partial"] is False
        assert data["forecast"]["total"] is None and data["forecast"]["totals_by_currency"] == []
        assert data["forecast"]["exclusions"][0]["locator"] == "Partidas!D2"
        assert "selecciona una nueva revisión" in data["reason_text"]
        assert (await client.get(endpoint(project), headers=headers)).json() == data
        corrupt = await upload_revision(
            db, storage, tenant, project, "corrupto.xlsx", b"not a workbook"
        )
        rejected = await client.put(
            endpoint(project, "sources/forecast"), json=source(corrupt), headers=headers
        )
        assert (
            rejected.status_code == 409
            and rejected.json()["detail"]["code"] == "invalid_xlsx_workbook"
        )
        assert (await client.get(endpoint(project), headers=headers)).json() == data


@pytest.mark.asyncio
async def test_partial_budget_is_persisted_with_exclusion_reasons_and_no_variance(
    pg, tmp_path
) -> None:
    db, role = pg
    storage = LocalFileStorageService(base_dir=tmp_path)
    tenant, project = await tenant_and_project(db)
    baseline = await upload_revision(
        db, storage, tenant, project, "contrato.xlsx", workbook("EUR", "100")
    )
    forecast = await upload_revision(
        db, storage, tenant, project, "revision-parcial.xlsx", workbook("EUR", "120", partial=True)
    )
    headers = {"X-Test-Tenant": str(tenant)}
    async with api(db, role, storage) as client:
        assert (
            await client.put(
                endpoint(project, "sources/contracted"), json=source(baseline), headers=headers
            )
        ).status_code == 200
        selected = await client.put(
            endpoint(project, "sources/forecast"), json=source(forecast), headers=headers
        )
        assert selected.status_code == 200, selected.text
        data = (await client.get(endpoint(project), headers=headers)).json()
        assert data == selected.json()
        assert data["status"] == "partial" and data["reason"] == "excluded_rows_or_sheets"
        assert data["deviation"] is None and data["top_deviations"] == []
        assert data["forecast"]["total"] is None
        assert Decimal(data["forecast"]["totals_by_currency"][0]["amount"]) == 120
        assert [
            (item["scope"], item["locator"], item["reason"])
            for item in data["forecast"]["exclusions"]
        ] == [
            ("row", "Partidas!D3", "unverified_xlsx_cell"),
            ("sheet", "Acabados", "hidden_sheet"),
        ]
        assert all(item["reason_text"] for item in data["forecast"]["exclusions"])


@pytest.mark.asyncio
async def test_already_parsed_bc3_and_database_isolation(pg, tmp_path) -> None:
    db, role = pg
    storage = LocalFileStorageService(base_dir=tmp_path)
    tenant, project = await tenant_and_project(db)
    outsider, outside_project = await tenant_and_project(db)
    bc3 = await upload_revision(
        db, storage, tenant, project, "contrato.bc3", b"BC3 parser input fixture"
    )
    foreign = await upload_revision(
        db, storage, outsider, outside_project, "ajeno.xlsx", workbook("EUR", "100")
    )
    forecast = await upload_revision(
        db, storage, tenant, project, "prevision.xlsx", workbook("EUR", "120")
    )
    headers = {"X-Test-Tenant": str(tenant)}
    async with api(db, role, storage) as client:
        pending = await client.put(
            endpoint(project, "sources/contracted"), json=source(bc3), headers=headers
        )
        assert (
            pending.status_code == 409
            and pending.json()["detail"]["code"] == "bc3_parsed_lines_not_available"
        )
        invalid_scope = await client.put(
            endpoint(project, "sources/contracted"), json=source(foreign), headers=headers
        )
        assert invalid_scope.status_code == 404
        async with AsyncSession(bind=db, join_transaction_mode="create_savepoint") as session:
            await actor_context(db, role, tenant)
            assert (
                await stage_parsed_bc3_budget(
                    session,
                    bc3,
                    {
                        "header": {"currency": "EUR"},
                        "chapters": [
                            {
                                "code": "01#",
                                "units": [
                                    {"code": "A.01", "total": "100.25", "description": "Hormigón"},
                                ],
                            }
                        ],
                    },
                )
                is None
            )
            await session.commit()
            await db.execute(text("RESET ROLE"))
        selected = await client.put(
            endpoint(project, "sources/contracted"), json=source(bc3), headers=headers
        )
        assert selected.status_code == 200, selected.text
        selected_forecast = await client.put(
            endpoint(project, "sources/forecast"), json=source(forecast), headers=headers
        )
        assert selected_forecast.status_code == 200, selected_forecast.text
        data = selected_forecast.json()
        evidence = data["top_deviations"][0]["contracted_evidence"]
        assert evidence == {
            **source(bc3),
            "file": "contrato.bc3",
            "format": "bc3",
            "sheet": None,
            "cell": None,
            "locator": "BC3:partida:A.01",
        }
        assert Decimal(data["deviation"]["amount"]) == Decimal("19.75")

    await actor_context(db, role, tenant)
    assert [await db.scalar(text(f"SELECT count(*) FROM {table}")) for table in _TABLES] == [
        2,
        2,
        1,
    ]
    await actor_context(db, role, outsider)
    assert [await db.scalar(text(f"SELECT count(*) FROM {table}")) for table in _TABLES] == [
        0,
        0,
        0,
    ]
    with pytest.raises(DBAPIError, match="row-level security"):
        async with db.begin_nested():
            await db.execute(
                text("""
                INSERT INTO budget_forecast_sources
                  (tenant_id, project_id, role, document_id, revision_id, filename, source_format, selected_by)
                VALUES (:t, :p, 'contracted', :d, :r, 'a.xlsx', 'xlsx', :actor)
            """),
                {
                    "t": tenant,
                    "p": project,
                    "d": forecast.document_id,
                    "r": forecast.revision_id,
                    "actor": uuid4(),
                },
            )
    # Even with the attacker project's own tenant context, a foreign revision cannot be relabelled.
    with pytest.raises(DBAPIError, match="foreign key constraint"):
        async with db.begin_nested():
            await db.execute(
                text("""
                INSERT INTO budget_forecast_sources
                  (tenant_id, project_id, role, document_id, revision_id, filename, source_format, selected_by)
                VALUES (:t, :p, 'contracted', :d, :r, 'a.xlsx', 'xlsx', :actor)
            """),
                {
                    "t": outsider,
                    "p": outside_project,
                    "d": forecast.document_id,
                    "r": forecast.revision_id,
                    "actor": uuid4(),
                },
            )
    await actor_context(db, role, None)
    assert [await db.scalar(text(f"SELECT count(*) FROM {table}")) for table in _TABLES] == [
        0,
        0,
        0,
    ]


@pytest.mark.asyncio
async def test_selected_budget_observations_do_not_grant_b10_authority_in_either_writer(
    pg, tmp_path
):
    from datetime import timedelta

    from src.analysis.adapters.graph.project_coherence_result import ProjectCoherenceResult
    from src.analysis.adapters.graph.project_graph import write_snapshot
    from src.health.adapters.b10_runtime import integrated_b10_scoring
    from src.health.adapters.http import router as health_module
    from src.project_state.adapters.persistence.project_state_repository import (
        SqlAlchemyProjectStateRepository,
    )
    from src.projects.adapters.persistence.project_repository import SQLAlchemyProjectRepository
    from src.temporal.adapters.persistence.project_snapshot_repository import (
        SqlAlchemyProjectSnapshotRepository,
    )
    from src.temporal.application.snapshot_writer import SnapshotWriter
    from src.temporal.domain.project_snapshot import SnapshotTrigger

    db, role = pg
    await db.execute(
        text(
            f"GRANT SELECT ON contract_deadlines, document_artifacts, project_states, project_state_entities, review_items TO {role}"
        )
    )
    await db.execute(text(f"GRANT SELECT, INSERT ON project_snapshots TO {role}"))
    tenant, project = await tenant_and_project(db)
    outsider, _ = await tenant_and_project(db)
    storage = LocalFileStorageService(base_dir=tmp_path)
    baseline = await upload_revision(
        db, storage, tenant, project, "a.xlsx", workbook("EUR", "2400000")
    )
    forecast = await upload_revision(
        db, storage, tenant, project, "f.xlsx", workbook("EUR", "2544000")
    )
    async with api(db, role, storage) as client:
        for name, revision in (("contracted", baseline), ("forecast", forecast)):
            answer = await client.put(
                endpoint(project, f"sources/{name}"),
                json=source(revision),
                headers={"X-Test-Tenant": str(tenant)},
            )
            assert answer.status_code == 200, answer.text
        assert answer.json()["status"] == "comparable"
        assert answer.json()["deviation"]["percentage"] == "6.00"

    # Derive the boundaries from the actual HTTP selections, not seeded evidence.
    first_selected, last_selected = (
        await db.execute(
            text(
                "SELECT min(selected_at), max(selected_at) FROM budget_forecast_sources "
                "WHERE tenant_id=:tenant AND project_id=:project"
            ),
            {"tenant": tenant, "project": project},
        )
    ).one()
    assert first_selected is not None and last_selected is not None
    await actor_context(db, role, tenant)
    async with AsyncSession(bind=db, join_transaction_mode="create_savepoint") as scoped:
        from src.budget_forecast.repository import BudgetForecastRepository

        selected = BudgetForecastRepository(scoped, tenant, project)
        assert (
            await selected.snapshots(selected_by_cutoff=first_selected - timedelta(microseconds=1))
            == {}
        )
        assert set(await selected.snapshots(selected_by_cutoff=last_selected)) == {
            "contracted",
            "forecast",
        }
        snapshots = SqlAlchemyProjectSnapshotRepository(scoped)
        scoring = integrated_b10_scoring(scoped)
        first = await SnapshotWriter(
            project_state_repository=SqlAlchemyProjectStateRepository(scoped),
            snapshot_repository=snapshots,
            b10=scoring,
        ).write_snapshot(project, tenant, SnapshotTrigger.REVISION_INGESTED)
        v0 = {key: value for key, value in first.health_vector.items() if key != "b10"}
        result = await write_snapshot(
            {
                "project_id": project,
                "tenant_id": tenant,
                "artifacts": [],
                "coherence_result": ProjectCoherenceResult(
                    overall_score=None,
                    signal_count=0,
                    finding_count=0,
                    artifact_count=0,
                    llm_on=False,
                ),
                "health_result": v0,
                "snapshot_repository": snapshots,
                "b10_scoring": scoring,
            }
        )
        latest = await snapshots.latest(project, tenant)
        assert result["snapshot_id"] is not None
        assert (
            latest is not None and latest.snapshot_id == result["snapshot_id"] != first.snapshot_id
        )
        for snapshot in (first, latest):
            report = snapshot.health_vector["b10"]
            assert all(
                report[key]["score"] is None
                for key in ("schedule", "cost", "deliverables", "contract_v1")
            )
            assert report["cost"]["reason_code"] == "budget_contracted_missing"
            assert report["cost"]["inputs"]["deviation_amount"] is None
            assert {
                key: value for key, value in snapshot.health_vector.items() if key != "b10"
            } == v0

        async def test_actor(request: Request) -> User:
            return User(
                id=uuid4(),
                tenant_id=UUID(request.headers["X-Test-Tenant"]),
                is_active=True,
                role=UserRole.USER,
            )

        app = FastAPI()
        app.include_router(health_module.router, prefix="/api/v1")
        app.dependency_overrides.update(
            {
                get_current_user: test_actor,
                health_module.get_snapshot_repository: lambda: snapshots,
                health_module.get_project_repository: lambda: SQLAlchemyProjectRepository(scoped),
            }
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            health_path = f"/api/v1/projects/{project}/health"
            own = await client.get(health_path, headers={"X-Test-Tenant": str(tenant)})
            assert own.status_code == 200, own.text
            assert own.json()["b10"]["cost"]["score"] is None
            assert (
                await client.get(health_path, headers={"X-Test-Tenant": str(outsider)})
            ).status_code == 404
        await scoped.rollback()
