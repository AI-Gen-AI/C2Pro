"""Excel presentation of the dates and bands already selected by the plan."""

from collections.abc import Iterable

from src.procurement.adapters.purchase_plan_excel import DeadlineRow
from src.procurement.domain.package_deadlines import ProcurementTimingOrigin
from src.procurement.domain.plan_projection import PlanRow, PurchaseBand

_BAND_LABELS = {
    PurchaseBand.LATE: "Tarde",
    PurchaseBand.TIGHT: "Justo",
    PurchaseBand.ON_TIME: "A tiempo",
}
_SOURCE_LABELS = {
    ProcurementTimingOrigin.APPROVED_SOURCE: "Fuente aprobada",
    ProcurementTimingOrigin.USER_CONFIRMED: "Confirmación del usuario",
    ProcurementTimingOrigin.SUPPLIER_CONFIRMED: "Confirmación del proveedor",
    ProcurementTimingOrigin.PROJECT_DEFAULT: "Valor por defecto del proyecto",
    ProcurementTimingOrigin.C2PRO_ESTIMATE: "Estimación de C2Pro",
}


def map_plan_excel_deadlines(plan: Iterable[PlanRow]) -> tuple[DeadlineRow, ...]:
    """Adapt existing rows in plan order, without querying, recomputing, or exporting opaque IDs."""
    deadlines: list[DeadlineRow] = []
    for row in plan:
        package = row.package
        limit = package.shown_limit
        date_label = (
            "Estimado" if package.limit_is_estimate
            else "Confirmado" if limit is not None
            else "Sin fecha confirmada"
        )
        labels = () if limit is None or package.buy_by is None else tuple(
            dict.fromkeys(_SOURCE_LABELS[source.origin] for source in package.buy_by.sources)
        )
        deadlines.append(DeadlineRow(
            package.reference, "Comprar antes de", date_label, limit, "; ".join(labels) or None, None,
        ))
        band_label = (
            _BAND_LABELS[row.band] if row.band is not None else
            "No aplica" if package.purchased else "Sin evaluar"
        )
        deadlines.append(DeadlineRow(package.reference, "Plazo", band_label, row.days_remaining, None, None))
    return tuple(deadlines)
