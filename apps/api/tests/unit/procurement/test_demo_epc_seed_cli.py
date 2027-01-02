"""El sembrado de la demo: camino seco, rechazos y escritura sobre una sesión de mentira.

Solo pruebas. No abre base de datos: la sesión es un doble que apunta lo que se le pide.
"""

import json
from uuid import UUID, uuid4

import pytest

from scripts.seed_demo_epc_packages_timing import (
    DEMO_PACKAGES,
    DemoSeedRefused,
    apply_plan,
    main,
)


class _Row:
    def __init__(self, id: UUID) -> None:
        self.id = id


class _Result:
    def __init__(self, row: _Row | None) -> None:
        self._row = row

    def one_or_none(self) -> _Row | None:
        return self._row


class FakeSession:
    """Sesión mínima: el proyecto existe, cada paquete tiene nodo y vínculo, o no."""

    def __init__(
        self, *, project_exists: bool = True, missing_package: str | None = None,
    ) -> None:
        self.project_exists = project_exists
        self.missing_package = missing_package
        self.statements: list[str] = []
        self.package_ids: list[UUID] = []

    async def scalar(self, statement, params=None):
        sql = str(statement)
        self.statements.append(sql)
        if "EXISTS(SELECT 1 FROM projects" in sql:
            return self.project_exists
        reference = (params or {}).get("reference")
        if "wbs_node_id FROM procurement_packages" in sql:
            return None if reference == self.missing_package else uuid4()
        return None

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append(sql)
        if sql.strip().startswith("UPDATE public.procurement_packages"):
            package_id = uuid4()
            self.package_ids.append(package_id)
            return _Result(_Row(package_id))
        return _Result(None)


async def _ficha_date(session, *, tenant, project, node, activity, expected):
    """Doble de la lectura del documento aprobado: devuelve el vínculo y el localizador."""

    return _ficha_date.pending.pop(0), "Sheet!2"


_ficha_date.pending = []


class TestApplyPlan:
    """La escritura recorre todos los paquetes y sus etapas, o se niega entera."""

    @pytest.mark.asyncio
    async def test_escribe_cada_paquete_y_contar_las_etapas(self):
        session = FakeSession()
        _ficha_date.pending = [uuid4() for item in DEMO_PACKAGES if item.required_on_site]
        summary = await apply_plan(
            session, tenant=uuid4(), project=uuid4(), confirmed_by=uuid4(), linked_date=_ficha_date,
        )
        assert summary["packages"] == [item.reference for item in DEMO_PACKAGES]
        assert summary["stages"] == sum(len(item.stages) for item in DEMO_PACKAGES)
        assert len(session.package_ids) == len(DEMO_PACKAGES)

    @pytest.mark.asyncio
    async def test_se_niega_si_el_proyecto_no_esta_en_el_tenant(self):
        session = FakeSession(project_exists=False)
        with pytest.raises(DemoSeedRefused):
            await apply_plan(session, tenant=uuid4(), project=uuid4(), confirmed_by=uuid4())
        assert session.package_ids == []

    @pytest.mark.asyncio
    async def test_se_niega_si_falta_un_paquete(self):
        reference = DEMO_PACKAGES[0].reference
        session = FakeSession(missing_package=reference)
        with pytest.raises(DemoSeedRefused) as error:
            await apply_plan(session, tenant=uuid4(), project=uuid4(), confirmed_by=uuid4())
        assert reference in str(error.value)


class TestCommandLine:
    """El programa no escribe nada sin `--confirm` y avisa con códigos distintos."""

    def test_el_camino_seco_imprime_el_plan_y_no_escribe(self, capsys):
        code = main(["--tenant-id", str(uuid4()), "--project-id", str(uuid4()), "--dry-run"])
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["dry_run"] is True
        assert len(payload["packages"]) == len(DEMO_PACKAGES)

    def test_sin_confirmar_devuelve_tres_y_lo_dice(self, capsys):
        code = main(["--tenant-id", str(uuid4()), "--project-id", str(uuid4())])
        captured = capsys.readouterr()
        assert code == 3
        assert "--confirm" in captured.err

    def test_un_identificador_que_no_es_uuid_devuelve_uno(self, capsys):
        code = main(["--tenant-id", "no-es-un-uuid", "--project-id", str(uuid4()), "--dry-run"])
        captured = capsys.readouterr()
        assert code == 1
        assert "error" in captured.err
