"""Budget forecast contracts and Excel upload routing (TS-UD-DOC-XLS-001)."""

import json
import runpy
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from openpyxl import Workbook

from src.budget_forecast.router import router
from src.budget_forecast.summary import BudgetDeviation, BudgetMoney
from src.documents.adapters.parsers.composite_file_parser import CompositeFileParser
from src.documents.domain.models import Document, DocumentStatus, DocumentType

ROOT = Path(__file__).resolve().parents[5]


def test_forecast_contract_matches_registered_route_json_and_yaml() -> None:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    live = app.openapi()
    snapshots = [
        json.loads((ROOT / "apps/web/schema/api.json").read_text()),
        yaml.safe_load((ROOT / "docs/api/openapi.yaml").read_text()),
    ]
    for snap in snapshots:
        for path, methods in live["paths"].items():
            assert snap["paths"][path] == methods
        for name, schema in live["components"]["schemas"].items():
            if name.startswith("Budget"):
                assert snap["components"]["schemas"][name] == schema


def test_budget_decimals_keep_exact_string_values_and_nullable_percentage() -> None:
    amount = Decimal("1234567890123456.000001")
    money = BudgetMoney(amount=amount, currency="EUR")
    deviation = BudgetDeviation(amount=-amount, currency="EUR", percentage=Decimal("-13.50"))

    assert isinstance(money.amount, Decimal)
    assert money.model_dump(mode="json")["amount"] == "1234567890123456.000001"
    assert deviation.model_dump(mode="json") == {
        "amount": "-1234567890123456.000001",
        "currency": "EUR",
        "percentage": "-13.50",
    }
    deviation.percentage = None
    assert deviation.model_dump(mode="json")["percentage"] is None


def test_budget_forecast_supabase_is_exact_mirror_of_alembic() -> None:
    migration = runpy.run_path(
        str(ROOT / "apps/api/alembic/versions/20261220_0004_budget_forecast.py")
    )
    assert (ROOT / "supabase/migrations" / migration["SUPABASE_MIRROR"]).read_text() == migration[
        "supabase_sql"
    ]()


def test_budget_candidate_has_a_single_global_alembic_head() -> None:
    scripts = ScriptDirectory(str(ROOT / "apps/api/alembic"))
    # La cabeza la mueve cada migración nueva que se apoya en la cadena; la última, el
    # directorio de clientes del barrido N4 (20270101_0003), que cuelga de la provisión
    # mensual de topes N4 (20270101_0002) y esta de la marca de proyecto sintético
    # (ADR-038, 20270101_0001).
    assert scripts.get_heads() == ["20270101_0003"]
    directory = scripts.get_revision("20270101_0003")
    assert directory is not None and directory.down_revision == "20270101_0002"
    rollovers = scripts.get_revision("20270101_0002")
    assert rollovers is not None and rollovers.down_revision == "20270101_0001"
    synthetic = scripts.get_revision("20270101_0001")
    assert synthetic is not None and synthetic.down_revision == "20261230_0004"
    critical = scripts.get_revision("20261230_0003")
    assert critical is not None and critical.down_revision == "20261230_0002"
    audit = scripts.get_revision("20261230_0002")
    assert audit is not None and audit.down_revision == "20261230_0001"
    cycle = scripts.get_revision("20261230_0004")
    assert cycle is not None and cycle.down_revision == "20261230_0003"
    package_links = scripts.get_revision("20261230_0001")
    assert package_links is not None and package_links.down_revision == "20261225_0001"
    package_links = scripts.get_revision("20261230_0001")
    assert package_links is not None and package_links.down_revision == "20261225_0001"
    madrid = scripts.get_revision("20261230_0002")
    assert madrid is not None and madrid.down_revision == "20261230_0001"
    role_source = scripts.get_revision("20261225_0001")
    assert role_source is not None and role_source.down_revision == "20261223_0005"
    role_review = scripts.get_revision("20261223_0005")
    assert role_review is not None and role_review.down_revision == "20261229_0001"
    baseline = scripts.get_revision("20261229_0001")
    assert baseline is not None and baseline.down_revision == "20261228_0001"
    timing = scripts.get_revision("20261228_0001")
    assert timing is not None and timing.down_revision == "20261227_0001"
    operator = scripts.get_revision("20261227_0001")
    assert operator is not None and operator.down_revision == "20261225_0002"
    egress = scripts.get_revision("20261225_0002")
    assert egress is not None and egress.down_revision == "20261223_0004"
    statuses = scripts.get_revision("20261223_0004")
    assert statuses is not None and statuses.down_revision == "20261223_0003"
    components = scripts.get_revision("20261223_0003")
    assert components is not None and components.down_revision == "20261223_0002"
    procurement = scripts.get_revision("20261223_0002")
    assert procurement is not None and procurement.down_revision == "20261223_0001"
    level = scripts.get_revision("20261223_0001")
    assert level is not None and level.down_revision == "20261220_0004"


def test_budget_migration_follows_the_integrated_deadline_chain() -> None:
    scripts = ScriptDirectory(str(ROOT / "apps/api/alembic"))
    budget = scripts.get_revision("20261220_0004")
    deadline_match = scripts.get_revision("20261220_0003")
    deadlines = scripts.get_revision("20261220_0002")

    assert budget is not None
    assert deadline_match is not None
    assert deadlines is not None
    assert Path(budget.path).name == "20261220_0004_budget_forecast.py"
    assert budget.down_revision == deadline_match.revision
    assert Path(deadline_match.path).name == "20261220_0003_deadline_schedule_match.py"
    assert deadline_match.down_revision == deadlines.revision
    assert Path(deadlines.path).name == "20261220_0002_contract_deadlines.py"
    assert (ROOT / "supabase/migrations/20261220000300_deadline_schedule_match.sql").is_file()


def _save_upload(tmp_path: Path, headers: list[str], row: list[object]) -> tuple[Document, Path]:
    from uuid import uuid4

    xlsx = tmp_path / "budget.xlsx"
    book = Workbook()
    book.active.append(headers)
    book.active.append(row)
    book.save(xlsx)
    book.close()
    return (
        Document(
            id=uuid4(),
            tenant_id=uuid4(),
            project_id=uuid4(),
            document_type=DocumentType.BUDGET,
            filename=xlsx.name,
            upload_status=DocumentStatus.UPLOADED,
            file_format=".xlsx",
        ),
        xlsx,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("amount_header", ["Importe previsto", "Forecast amount", "Valor previsto (EUR)"])
async def test_forecast_upload_does_not_bypass_the_amount_only_contract(
    tmp_path: Path, amount_header: str
) -> None:
    # Forecast amounts must be literal, even when the workbook declares currency.
    doc, path = _save_upload(tmp_path, ["Partida", amount_header, "Moneda"], ["P.01", "=100+25", "EUR"])
    with pytest.raises(ValueError, match="Excel budget parsing failed"):
        await CompositeFileParser.create().parse_document_file(doc, path)


@pytest.mark.asyncio
async def test_generic_amount_only_upload_still_retains_b1_shape(tmp_path: Path) -> None:
    doc, path = _save_upload(tmp_path, ["Concepto", "Importe"], ["Cable", 125.10])
    parsed = await CompositeFileParser.create().parse_document_file(doc, path)
    row = parsed["budget"][0]
    assert (row["item"], row["quantity"], row["unit_price"], row["total"]) == ("Cable", None, None, 125.10)
    assert parsed["document_coverage"]["origin"] == "excel_file_parser"


@pytest.mark.asyncio
async def test_normal_upload_parser_reads_amount_only_forecast(tmp_path) -> None:
    from uuid import uuid4

    xlsx = tmp_path / "prevision.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.append(["Partida", "Importe previsto", "Moneda"])
    sheet.append(["P.01", 125.10, "EUR"])
    hidden = book.create_sheet("Previous forecast")
    hidden.append(["Partida", "Importe previsto", "Moneda"])
    hidden.append(["P.01", 100, "EUR"])
    hidden.sheet_state = "hidden"
    book.save(xlsx)
    book.close()
    doc = Document(
        id=uuid4(),
        tenant_id=uuid4(),
        project_id=uuid4(),
        document_type=DocumentType.BUDGET,
        filename=xlsx.name,
        upload_status=DocumentStatus.UPLOADED,
        file_format=".xlsx",
    )
    parsed = await CompositeFileParser.create().parse_document_file(doc, xlsx)
    assert parsed["budget"] == [{"item": "P.01", "total": "125.1", "currency": "EUR"}]
    assert parsed["document_coverage"]["status"] == "UNVERIFIED"
