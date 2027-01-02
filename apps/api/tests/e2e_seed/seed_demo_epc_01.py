"""Sembrado sintético del recorrido del comprador (M-5) sobre el proyecto "Demo-EPC-01".

La prueba de Playwright ``apps/web/src/tests/e2e/buyer-journey-demo-epc-01.spec.ts`` recorre lo
que hará un comprador: sube el contrato, ve el bloqueo de IA, concede el consentimiento, mira los
hallazgos, el plan de compras con sus tres importes, el calendario y las alertas. Este módulo deja
el proyecto en el estado del que parte ese recorrido, con datos **ficticios**:

* el proyecto ``Demo-EPC-01`` del tenant de E2E;
* la autorización de cliente que ampara el envío a IA y la asignación de administrador de IA del
  usuario de E2E (sin ellas la pantalla de consentimiento no ofrece conceder nada);
* una WBS aprobada con tres nodos y tres paquetes de compra enlazados, con fecha en obra,
  recorrido acreditado (fabricación, transporte, inspección), estado de compra e importe comprado;
* una alerta abierta, para que la página de Alertas tenga algo que enseñar.

No crea documentos: el contrato lo sube la propia prueba por la interfaz, que es parte del
recorrido. No crea líneas de presupuesto: el contratado y el coste previsto llegan con el
presupuesto aprobado del proyecto (documento real del piloto), así que aquí quedan «sin dato» y la
prueba lo comprueba como tal, nunca inventando un importe.

Idempotente: cada pieza se comprueba antes de escribir. Sin ``--confirm`` no escribe nada.

Uso::

    python -m tests.e2e_seed.seed_demo_epc_01 --dry-run
    python -m tests.e2e_seed.seed_demo_epc_01 --confirm

Códigos de salida: 0 correcto (o simulación), 1 datos o argumentos inválidos, 2 el tenant o el
usuario de E2E no existen.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.adapters.persistence.models import Alert as AlertORM
from src.analysis.domain.enums import AlertSeverity, AlertStatus, AlertType
from src.core.approval import ApprovalStatus
from src.core.auth.models import Tenant, User
from src.core.database import close_db, get_raw_session, get_session_with_tenant, init_db
from src.procurement.adapters.persistence.package_plan_repository import PackagePlanRepository
from src.projects.adapters.persistence.models import ProjectORM
from src.wbs.adapters.persistence.governance_repository import Actor
from src.wbs.application.governed_change_service import (
    AddNode,
    NodeSpec,
    WBSGovernedChangeService,
)
from src.wbs.domain.governance import ActorKind

PROJECT_ID = UUID("00000000-0000-4000-8000-0000000d3e01")
PROJECT_NAME = "Demo-EPC-01"
PROJECT_CODE = "DEMO-EPC-01"
ALERT_ID = UUID("00000000-0000-4000-8000-0000000d3e02")
ALERT_TITLE = "Desviación de presupuesto con evidencia documental"

CUSTOMER_AUTHORIZATION_LOCATOR = "fixture://demo-epc-01/consentimiento-cliente-sintetico"
CUSTOMER_AUTHORIZATION_DAYS = 365

# Recorrido y fechas: valores de la ficha de la demo, todos ficticios.
WBS_ROOT_CODE = "1"
WBS_NODES: tuple[tuple[str, str, str], ...] = (
    ("1.1", "Movimiento de tierras", "work_package"),
    ("1.2", "Estructura metálica", "work_package"),
    ("1.3", "Instalaciones", "work_package"),
)

STATUS_PENDING_OFFERS = "pending_offers"
STATUS_ORDER_ISSUED = "order_issued"


@dataclass(frozen=True, slots=True)
class RouteStep:
    stage: str
    days: int
    origin: str
    reference: str
    predecessors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DemoPackage:
    reference: str
    name: str
    wbs_code: str
    required_in_days: int
    amount: Decimal
    status: str
    steps: tuple[RouteStep, ...]


PACKAGES: tuple[DemoPackage, ...] = (
    DemoPackage(
        reference="P-01",
        name="Estructura metálica de nave",
        wbs_code="1.2",
        required_in_days=120,
        amount=Decimal("1250000.00"),
        status=STATUS_ORDER_ISSUED,
        steps=(
            RouteStep("fabrication", 75, "approved_source", "Ficha demo: fabricación en taller"),
            RouteStep("transport", 20, "approved_source", "Ficha demo: transporte a obra", ("fabrication",)),
            RouteStep("inspection_or_fat", 5, "supplier_confirmed", "Ficha demo: inspección en fábrica", ("fabrication",)),
            RouteStep(
                "customs",
                0,
                "supplier_confirmed",
                "No aplica: suministro nacional, sin despacho de aduana",
                ("transport",),
            ),
        ),
    ),
    DemoPackage(
        reference="P-02",
        name="Equipo de bombeo",
        wbs_code="1.3",
        required_in_days=75,
        amount=Decimal("480000.00"),
        status=STATUS_PENDING_OFFERS,
        steps=(
            RouteStep("fabrication", 45, "supplier_confirmed", "Ficha demo: plazo de bombeo"),
            RouteStep(
                "inspection_or_fat",
                0,
                "supplier_confirmed",
                "No aplica: la ficha no prevé inspección ni FAT",
                ("fabrication",),
            ),
            RouteStep("transport", 10, "approved_source", "Ficha demo: transporte a obra", ("fabrication",)),
            RouteStep(
                "customs",
                0,
                "supplier_confirmed",
                "No aplica: suministro nacional, sin despacho de aduana",
                ("transport",),
            ),
        ),
    ),
    DemoPackage(
        reference="P-03",
        name="Hormigón de cimentación",
        wbs_code="1.1",
        required_in_days=40,
        amount=Decimal("320000.00"),
        status=STATUS_PENDING_OFFERS,
        steps=(
            RouteStep("fabrication", 15, "c2pro_estimate", "Ficha demo: estimación de suministro"),
            RouteStep(
                "inspection_or_fat",
                0,
                "c2pro_estimate",
                "No aplica: la ficha no prevé inspección ni FAT",
                ("fabrication",),
            ),
            RouteStep("transport", 5, "c2pro_estimate", "Ficha demo: transporte local", ("fabrication",)),
            RouteStep(
                "customs",
                0,
                "c2pro_estimate",
                "No aplica: suministro nacional, sin despacho de aduana",
                ("transport",),
            ),
        ),
    ),
)


class SeedError(RuntimeError):
    """El proyecto o el tenant de partida no son los que la prueba necesita."""


# ── Tenant, proyecto, consentimiento y alerta ────────────────────────────────────────────


async def _allow_self_approval(db: AsyncSession, tenant_id: UUID) -> bool:
    """Un solo humano en el tenant de E2E: puede aprobar la WBS que él mismo envió.

    Es la misma relajación declarada que usa el sembrado de la UAT integral: un tenant sintético
    con un único usuario no puede cumplir la separación de funciones. No es un estado seguro y no
    se aplica a ningún tenant real.
    """
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise SeedError(f"el tenant {tenant_id} no existe")
    settings = dict(tenant.settings or {})
    governance = dict(settings.get("wbs_governance") or {})
    if governance.get("require_distinct_approver") is False:
        return False
    governance["require_distinct_approver"] = False
    settings["wbs_governance"] = governance
    tenant.settings = settings
    await db.flush()
    return True


async def _upsert_project(db: AsyncSession, tenant_id: UUID) -> bool:
    existing = await db.get(ProjectORM, PROJECT_ID)
    if existing is not None:
        existing.name = PROJECT_NAME
        existing.code = PROJECT_CODE
        existing.status = "active"
        return False
    db.add(
        ProjectORM(
            id=PROJECT_ID,
            tenant_id=tenant_id,
            name=PROJECT_NAME,
            code=PROJECT_CODE,
            status="active",
            project_type="construction",
            description="Proyecto sintético del recorrido del comprador (M-5). Ningún dato es real.",
            currency="EUR",
        )
    )
    await db.flush()
    return True


async def _upsert_consent(db: AsyncSession, tenant_id: UUID, user_id: UUID) -> dict[str, bool]:
    """La autorización de cliente y el administrador de IA que hacen usable la pantalla.

    Sin una autorización vigente la pantalla de consentimiento solo puede decir que no hay
    ninguna registrada; con ella, un administrador de IA del proyecto puede conceder y revocar.
    Las dos filas son de operación, no del comprador: por eso las siembra este script y no la prueba.
    """
    created_admin = await db.scalar(
        text(
            """
            INSERT INTO public.project_ai_admin_assignments (tenant_id, project_id, user_id)
            VALUES (:tenant, :project, :user)
            ON CONFLICT DO NOTHING
            RETURNING user_id
            """
        ),
        {"tenant": tenant_id, "project": PROJECT_ID, "user": user_id},
    )
    created_evidence = await db.scalar(
        text(
            """
            INSERT INTO public.project_ai_customer_authorizations
                (tenant_id, project_id, id, evidence_locator, verified_by, valid_from, valid_until)
            SELECT :tenant, :project, :id, :locator, 'seed-demo-epc-01',
                   clock_timestamp() - interval '1 day',
                   clock_timestamp() + :days
            WHERE NOT EXISTS (
                SELECT 1 FROM public.project_ai_customer_authorizations c
                WHERE c.tenant_id = :tenant AND c.project_id = :project
                  AND c.evidence_locator = :locator AND c.revoked_at IS NULL
            )
            RETURNING id
            """
        ),
        {
            "tenant": tenant_id,
            "project": PROJECT_ID,
            "id": uuid4(),
            "locator": CUSTOMER_AUTHORIZATION_LOCATOR,
            "days": timedelta(days=CUSTOMER_AUTHORIZATION_DAYS),
        },
    )
    return {"admin_created": created_admin is not None, "evidence_created": created_evidence is not None}


async def _upsert_alert(db: AsyncSession, tenant_id: UUID) -> bool:
    existing = await db.get(AlertORM, ALERT_ID)
    if existing is not None:
        existing.title = ALERT_TITLE
        existing.status = AlertStatus.OPEN
        return False
    db.add(
        AlertORM(
            id=ALERT_ID,
            tenant_id=tenant_id,
            project_id=PROJECT_ID,
            severity=AlertSeverity.MEDIUM,
            alert_type=AlertType.COHERENCE,
            title=ALERT_TITLE,
            message="El presupuesto de la partida 1.2 no coincide con el precio del contrato.",
            description=ALERT_TITLE,
            status=AlertStatus.OPEN,
            approval_status=ApprovalStatus.PENDING,
            affected_entities={"document_id": None},
        )
    )
    await db.flush()
    return True


# ── WBS aprobada ────────────────────────────────────────────────────────────────────────


async def _ensure_wbs(tenant_id: UUID, user_id: UUID) -> dict[str, UUID]:
    """Crea y aprueba la WBS mínima de la demo con el servicio gobernado, si no hay ninguna.

    Se usa el mismo servicio que la interfaz (no SQL a mano) para que los digests, la línea base y
    las guardas de ``wbs_nodes`` sean los que produce la aplicación.
    """
    async with get_session_with_tenant(tenant_id) as db:
        service = WBSGovernedChangeService(db)
        current = await service.repo.current_baseline(PROJECT_ID, tenant_id)
        if current is not None:
            nodes = await _baseline_nodes(db, current.id)
            return nodes
        actor = Actor(user_id=user_id, kind=ActorKind.HUMAN, role="admin")
        change_set = await service.create_change_set(
            project_id=PROJECT_ID,
            tenant_id=tenant_id,
            actor=actor,
            title="WBS sintética de Demo-EPC-01",
            description="Tres nodos de trabajo para el recorrido del comprador. Datos ficticios.",
        )

        def step_for(index: int, code: str, name: str, control_level: str):
            def step(minted: Sequence[UUID]) -> tuple[AddNode, Mapping[str, Any]]:
                if index == 0:
                    command = AddNode(spec=NodeSpec(name=name, code=code, control_level=control_level))
                else:
                    command = AddNode(
                        spec=NodeSpec(name=name, code=code, control_level=control_level),
                        parent_id=minted[0],
                        position=index,
                    )
                return command, {"seed": "demo-epc-01"}

            return step

        steps = [step_for(0, WBS_ROOT_CODE, "Obra Demo-EPC-01", "control_account")]
        steps += [
            step_for(index, code, name, control_level)
            for index, (code, name, control_level) in enumerate(WBS_NODES, start=1)
        ]
        result = await service.execute_add_sequence(
            project_id=PROJECT_ID,
            change_set_id=change_set.id,
            tenant_id=tenant_id,
            actor=actor,
            expected_revision=change_set.revision,
            steps=steps,
        )
        digest = await service.submit(
            project_id=PROJECT_ID,
            change_set_id=change_set.id,
            tenant_id=tenant_id,
            actor=actor,
            expected_revision=result.revision,
        )
        await service.approve(
            project_id=PROJECT_ID,
            change_set_id=change_set.id,
            tenant_id=tenant_id,
            actor=actor,
            expected_revision=result.revision,
            expected_digest=digest,
        )
        baseline = await service.repo.current_baseline(PROJECT_ID, tenant_id)
        if baseline is None:
            raise SeedError("la WBS se aprobó pero el proyecto no tiene línea base vigente")
        return await _baseline_nodes(db, baseline.id)


async def _baseline_nodes(db: AsyncSession, baseline_id: UUID) -> dict[str, UUID]:
    rows = await db.execute(
        text(
            """
            SELECT code, node_id FROM public.wbs_baseline_nodes
            WHERE baseline_id = :baseline ORDER BY code
            """
        ),
        {"baseline": baseline_id},
    )
    nodes = {str(row.code): row.node_id for row in rows}
    missing = [code for code, _name, _level in WBS_NODES if code not in nodes]
    if missing:
        raise SeedError(f"la WBS aprobada no tiene los nodos esperados: {missing}")
    return nodes


# ── Paquetes de compra, fechas y estado ─────────────────────────────────────────────────


async def _upsert_packages(tenant_id: UUID, user_id: UUID, nodes: Mapping[str, UUID]) -> list[str]:
    """Inserta los paquetes que falten con su fecha en obra, recorrido, estado e importe."""
    today = date.today()
    created: list[str] = []
    async with get_session_with_tenant(tenant_id) as db:
        repo = PackagePlanRepository(db, tenant_id, PROJECT_ID)
        existing = {row["reference"] for row in await repo.read()}
        for package in PACKAGES:
            if package.reference in existing:
                continue
            package_id = uuid4()
            await repo.create(
                package_id,
                {
                    "reference": package.reference,
                    "name": package.name,
                    "wbs_node_id": nodes[package.wbs_code],
                    "incoterm_code": None,
                    "incoterm_place": None,
                },
                [],
            )
            required_on_site = today + timedelta(days=package.required_in_days)
            await db.execute(
                text(
                    """
                    UPDATE procurement_packages
                       SET required_on_site = :required_on_site,
                           timing_confirmed_at = clock_timestamp(),
                           timing_confirmed_by = :confirmed_by,
                           route_order_evidence_origin = 'approved_source',
                           route_order_evidence_ref = :order_ref
                     WHERE tenant_id = :tenant AND project_id = :project AND id = :package
                    """
                ),
                {
                    "required_on_site": required_on_site,
                    "confirmed_by": user_id,
                    "order_ref": f"Ficha demo {package.reference}: orden del recorrido",
                    "tenant": tenant_id,
                    "project": PROJECT_ID,
                    "package": package_id,
                },
            )
            for step in package.steps:
                await db.execute(
                    text(
                        """
                        INSERT INTO procurement_package_route_steps
                            (id, tenant_id, project_id, package_id, stage, calendar_days,
                             evidence_origin, evidence_ref, predecessors, recorded_by)
                        VALUES (:id, :tenant, :project, :package, :stage, :days,
                                :origin, :reference, CAST(:predecessors AS text[]), :recorded_by)
                        """
                    ),
                    {
                        "id": uuid4(),
                        "tenant": tenant_id,
                        "project": PROJECT_ID,
                        "package": package_id,
                        "stage": step.stage,
                        "days": step.days,
                        "origin": step.origin,
                        "reference": step.reference,
                        "predecessors": list(step.predecessors),
                        "recorded_by": user_id,
                    },
                )
            await db.execute(
                text(
                    """
                    INSERT INTO procurement_package_status_history
                        (id, tenant_id, project_id, package_id, status, effective_on, recorded_at, actor_id)
                    VALUES (:id, :tenant, :project, :package, :status, :effective_on, clock_timestamp(), :actor)
                    """
                ),
                {
                    "id": uuid4(),
                    "tenant": tenant_id,
                    "project": PROJECT_ID,
                    "package": package_id,
                    "status": package.status,
                    "effective_on": today - timedelta(days=1),
                    "actor": user_id,
                },
            )
            await repo.set_amount(package_id, amount=package.amount, currency="EUR")
            created.append(package.reference)
        await db.commit()
    return created


# ── Punto de entrada ────────────────────────────────────────────────────────────────────


async def seed_demo_epc_01(*, tenant_id: UUID, user_id: UUID, dry_run: bool = False) -> dict[str, Any]:
    report: dict[str, Any] = {"dry_run": dry_run, "project_id": str(PROJECT_ID)}
    async with get_raw_session() as db:
        if await db.get(User, user_id) is None:
            raise SeedError(f"el usuario de E2E {user_id} no existe; siembra antes la tenencia de auth")
        report["self_approval_relaxed"] = await _allow_self_approval(db, tenant_id)
        report["project_created"] = await _upsert_project(db, tenant_id)
        report["consent"] = await _upsert_consent(db, tenant_id, user_id)
        report["alert_created"] = await _upsert_alert(db, tenant_id)
        if dry_run:
            await db.rollback()
        else:
            await db.commit()

    if dry_run:
        report["wbs"] = "no ejecutada (simulación)"
        report["packages_created"] = []
        return report

    nodes = await _ensure_wbs(tenant_id, user_id)
    report["wbs_nodes"] = {code: str(node_id) for code, node_id in nodes.items()}
    report["packages_created"] = await _upsert_packages(tenant_id, user_id, nodes)
    return report


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Siembra el proyecto sintético Demo-EPC-01 (M-5).")
    parser.add_argument("--tenant-id", type=UUID, default=None, help="tenant de E2E (por defecto, el del wedge)")
    parser.add_argument("--user-id", type=UUID, default=None, help="usuario de E2E (por defecto, el del wedge)")
    parser.add_argument("--dry-run", action="store_true", help="comprueba y no escribe nada")
    parser.add_argument("--confirm", action="store_true", help="escribe de verdad")
    return parser.parse_args(argv)


async def _main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.confirm == args.dry_run:
        print("Indica exactamente uno de --dry-run o --confirm.", file=sys.stderr)
        return 1
    from tests.e2e_seed.seed_wedge import TENANT_ID as DEFAULT_TENANT_ID
    from tests.e2e_seed.seed_wedge import USER_ID as DEFAULT_USER_ID

    tenant_id = args.tenant_id or DEFAULT_TENANT_ID
    user_id = args.user_id or DEFAULT_USER_ID
    await init_db()
    try:
        report = await seed_demo_epc_01(tenant_id=tenant_id, user_id=user_id, dry_run=args.dry_run)
    except SeedError as exc:
        print(f"DEMO-EPC-01 SEED FAILED: {exc}", file=sys.stderr)
        return 2
    finally:
        await close_db()
    print(f"DEMO-EPC-01 SEED tenant={tenant_id} user={user_id}")
    for key, value in report.items():
        print(f"  {key}={value}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
