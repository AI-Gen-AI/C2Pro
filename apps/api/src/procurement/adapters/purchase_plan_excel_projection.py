"""TS-JV1-PURCHASE-XLSX-002: known workbook rows from the operational plan projection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from src.procurement.adapters.purchase_plan_excel import ComponentRow, PackageRow, StatusRow

if TYPE_CHECKING:
    from src.procurement.adapters.http.package_plan_router import ProcurementPlanView


# Match the Spanish labels in the purchasing screen; never derive a status from history here.
_STATUS_TEXT = {
    "pending_offers": "Pendiente de pedir ofertas",
    "in_offers": "En ofertas",
    "awarded": "Adjudicado",
    "order_issued": "Pedido emitido",
    "in_fabrication": "En fabricación",
    "in_transit": "En tránsito",
    "received_on_site": "Recibido en obra",
}
_STRATEGY_TEXT = {
    "own_supply": "Suministro propio",
    "subcontract_with_supply": "Subcontrata con suministro",
    "subcontract_installation_only": "Subcontrata solo montaje",
}


@dataclass(frozen=True, slots=True)
class PurchasePlanCatalogRows:
    """Partial rows, intentionally not an export: no timing, allocation, alerts or indicator yet."""

    as_of: date
    packages: tuple[PackageRow, ...]
    components: tuple[ComponentRow, ...]
    history: tuple[StatusRow, ...]


def map_purchase_plan_catalog(plan: ProcurementPlanView) -> PurchasePlanCatalogRows:
    """Use the authorized plan's order, references and state without fetching or recalculating."""
    packages: list[PackageRow] = []
    components: list[ComponentRow] = []
    history: list[StatusRow] = []
    for package in plan.packages:
        packages.append(
            PackageRow(
                reference=package.reference,
                name=package.name,
                wbs_code=package.wbs.code,
                wbs_name=package.wbs.name,
                approved_baseline=f"Línea base {package.wbs.baseline_no}",
                status=_STATUS_TEXT[package.current_status.status]
                if package.current_status
                else "Sin estado registrado",
                incoterm=f"{package.incoterm.code} · {package.incoterm.place}"
                if package.incoterm
                else None,
                schedule_activity=None,
            )
        )
        components.extend(
            ComponentRow(
                package_reference=package.reference,
                reference=component.reference,
                name=component.name,
                strategy=_STRATEGY_TEXT[component.strategy],
                budget_reference=None,
                quantity=None,
                unit=None,
                amount=None,
                currency=None,
            )
            for component in package.components
        )
        history.extend(
            StatusRow(package.reference, _STATUS_TEXT[event.status], event.effective_on)
            for event in package.status_history
        )
    return PurchasePlanCatalogRows(plan.as_of, tuple(packages), tuple(components), tuple(history))
