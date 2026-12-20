import json
import runpy
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from openpyxl import Workbook

from src.budget_forecast.router import router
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


def test_budget_forecast_supabase_is_exact_mirror_of_alembic() -> None:
    migration = runpy.run_path(
        str(ROOT / "apps/api/alembic/versions/20261220_0002_budget_forecast.py")
    )
    assert (ROOT / "supabase/migrations" / migration["SUPABASE_MIRROR"]).read_text() == migration[
        "supabase_sql"
    ]()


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
