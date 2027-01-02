from pathlib import Path
from runpy import run_path

import yaml

from src.main import create_application

ROOT = Path(__file__).resolve().parents[5]


def test_procurement_components_supabase_mirror_is_exact():
    migration = run_path(str(ROOT / "apps/api/alembic/versions/20261223_0003_procurement_components.py"))
    assert (ROOT / "supabase/migrations" / migration["SUPABASE_MIRROR"]).read_text() == migration["supabase_sql"]()


def test_procurement_status_supabase_mirror_is_exact():
    migration = run_path(str(ROOT / "apps/api/alembic/versions/20261223_0004_procurement_status_history.py"))
    assert (ROOT / "supabase/migrations" / migration["SUPABASE_MIRROR"]).read_text() == migration["supabase_sql"]()


def test_operational_procurement_contract_matches_checked_in_schema():
    live = create_application().openapi()
    doc = yaml.safe_load((ROOT / "docs/api/openapi.yaml").read_text())
    codegen = yaml.safe_load((ROOT / "apps/web/schema/api.json").read_text())
    root = "/api/v1/projects/{project_id}/procurement-plan"
    package = f"{root}/packages/{{package_id}}"
    expected_routes = {
        root: {"get"},
        f"{root}/packages": {"post"},
        f"{package}/wbs-link": {"put"},
        f"{package}/status-events": {"post"},
        f"{package}/need-activities": {"get"},
        f"{package}/need-date-preview": {"get"},
        # Plazo del paquete: la escritura que faltaba para que la fecha en obra se pueda
        # producir desde la interfaz (#1620).
        f"{package}/timing": {"get", "put"},
        f"{package}/timing/confirm": {"post"},
        f"{package}/critical": {"put"},
        f"{package}/amount": {"put"},
        f"{package}/costs": {"get", "post"},
        f"{package}/costs/{{item_code}}": {"delete"},
        # Partidas contratadas: las rutas que añade esta rama. La del proyecto sirve para
        # elegir de dónde cuelga una línea de coste; las del paquete, para consultarlas,
        # declararlas y quitarlas.
        f"{root}/contracted-parts": {"get"},
        f"{package}/contracted-parts": {"get", "post"},
        f"{package}/contracted-parts/{{item_code}}": {"delete"},
    }
    paths = {path: ops for path, ops in live["paths"].items() if "/procurement-plan" in path}
    assert {path: set(ops) for path, ops in paths.items()} == expected_routes
    for stored in (doc, codegen):
        assert {path: ops for path, ops in stored["paths"].items() if "/procurement-plan" in path} == paths
        for name, schema in live["components"]["schemas"].items():
            if "Procurement" in name or name in {
                "PackageSourcingStrategy", "PackageStatus", "PurchaseBand", "Coverage",
                "PurchaseCoverageView", "PurchaseDeadlineView",
                "NeedActivityOption", "NeedActivityOptions", "NeedDateMissing", "NeedDatePreview",
                "PackageTimingStep", "PackageTimingStepView", "PackageTimingView", "SavePackageTiming", "ConfirmPackageTiming",
                "ProcurementTimingOrigin",
            }:
                assert stored["components"]["schemas"][name] == schema
