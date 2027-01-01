from datetime import date, datetime
from io import BytesIO
from uuid import UUID

from openpyxl import load_workbook

from src.procurement.adapters.plan_excel_deadlines import map_plan_excel_deadlines
from src.procurement.adapters.purchase_plan_excel import (
    PurchasePlanExport,
    build_purchase_plan_excel,
)
from src.procurement.domain.package_deadlines import (
    DeadlineValue,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.package_status_risk import PackageStatus
from src.procurement.domain.plan_projection import (
    PlanPackage,
    PurchasePolicy,
    project_purchase_plan,
)

AS_OF = date(2026, 12, 26)


def test_excel_preserves_projection_order_signed_days_and_source_labels():
    open_item = PlanPackage(
        UUID(int=1), "COM-03", PackageStatus.AWARDED,
        buy_by=DeadlineValue(date(2026, 12, 24), (
            TimingEvidence(ProcurementTimingOrigin.APPROVED_SOURCE, "opaque-internal-approval"),
            TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "opaque-internal-confirmation"),
        )),
    )
    bought = PlanPackage(UUID(int=2), "COM-01", PackageStatus.ORDER_ISSUED, has_issue_evidence=True)
    unknown = PlanPackage(
        UUID(int=3), "COM-04", PackageStatus.PENDING_OFFERS,
        buy_by=DeadlineValue(date(2026, 12, 27), (TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "estimate"),)),
    )
    rows = project_purchase_plan([unknown, bought, open_item], as_of=AS_OF, policy=PurchasePolicy())
    deadlines = map_plan_excel_deadlines(rows)
    book = load_workbook(BytesIO(build_purchase_plan_excel(PurchasePlanExport(
        title="Compras", as_of=AS_OF, deadlines=deadlines,
    ))))
    data = list(book["Plazos"].values)[6:]
    assert [line[0] for line in data] == ["COM-03", "COM-03", "COM-01", "COM-01", "COM-04", "COM-04"]
    assert data[0][1:] == (
        "Comprar antes de", "Confirmado", datetime(2026, 12, 24), "Fuente aprobada; Confirmación del usuario", None,
    )
    assert data[1][1:4] == ("Plazo", "Tarde", -2)
    assert data[3][1:4] == ("Plazo", "No aplica", None)
    assert data[4][1:] == ("Comprar antes de", "Sin fecha confirmada", None, None, None)
    # El estimado ya cuenta para el plazo: el día queda calculado (la marca «estimado» de la
    # columna de fecha la añade #1510, que es donde se enseña).
    assert data[5][1:4] == ("Plazo", "Sin evaluar", 1)


def test_no_plan_rows_remain_empty():
    assert map_plan_excel_deadlines(()) == ()
