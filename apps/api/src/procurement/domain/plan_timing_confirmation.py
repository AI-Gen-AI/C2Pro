"""Rules for editing and confirming purchase timing, independent of storage."""

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from src.procurement.domain.package_deadlines import (
    DeadlineValue,
    ProcurementTimingOrigin,
    TimingEvidence,
)


class TimingRevisionConflict(ValueError):
    """The edit targeted a different version of the package timing."""


class ActivityEvidenceConflict(ValueError):
    """The activity cannot be verified against the current approved schedule."""


@dataclass(frozen=True, slots=True)
class TimingScope:
    tenant_id: UUID
    project_id: UUID
    package_id: UUID


@dataclass(frozen=True, slots=True)
class ApprovedActivity:
    """Evidence from the approved schedule adapter, not from the form."""

    tenant_id: UUID
    project_id: UUID
    schedule_revision_id: UUID
    link_event_id: UUID
    wbs_baseline_id: UUID
    wbs_node_id: UUID
    activity_key: str
    locator: str
    approved_start: date

    def __post_init__(self) -> None:
        if not self.activity_key.strip() or not self.locator.strip():
            raise ValueError("approved activity requires an exact key and locator")


@dataclass(frozen=True, slots=True)
class PlanTimingValues:
    required_on_site: date | None = None
    delivery_days: int | None = None
    execution_days: int | None = None

    def __post_init__(self) -> None:
        for value in (self.delivery_days, self.execution_days):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError("durations require nonnegative integer calendar days")

    @property
    def has_values(self) -> bool:
        return any(value is not None for value in (self.required_on_site, self.delivery_days, self.execution_days))


@dataclass(frozen=True, slots=True)
class PackageTimingRevision:
    scope: TimingScope
    version: int
    values: PlanTimingValues
    activity: ApprovedActivity
    confirmed_by: UUID | None = None
    confirmed_at: datetime | None = None

    @property
    def confirmed(self) -> bool:
        return self.confirmed_by is not None


def _verify_scope(scope: TimingScope, evidence: ApprovedActivity) -> None:
    if (scope.tenant_id, scope.project_id) != (evidence.tenant_id, evidence.project_id):
        raise ActivityEvidenceConflict("activity evidence is outside the purchasing project")


def edit_timing(
    *, scope: TimingScope, previous: PackageTimingRevision | None, expected_version: int,
    values: PlanTimingValues, approved_activity: ApprovedActivity,
) -> PackageTimingRevision:
    """Make a draft; a future adapter must commit the expected version atomically."""
    if previous is not None and previous.scope != scope:
        raise TimingRevisionConflict("package timing belongs to a different scope")
    if expected_version != (previous.version if previous is not None else 0):
        raise TimingRevisionConflict("package timing version changed")
    _verify_scope(scope, approved_activity)
    return PackageTimingRevision(scope, expected_version + 1, values, approved_activity)


def confirm_timing(
    draft: PackageTimingRevision, *, expected_version: int,
    current_activity: ApprovedActivity | None, authorized_editor_id: UUID, confirmed_at: datetime,
) -> PackageTimingRevision:
    """Require a current verified activity; the caller must ensure authorization and atomicity."""
    if draft.version != expected_version or draft.confirmed:
        raise TimingRevisionConflict("package timing draft changed or is already confirmed")
    if current_activity is None or current_activity != draft.activity:
        raise ActivityEvidenceConflict("the approved activity changed or is no longer verifiable")
    _verify_scope(draft.scope, current_activity)
    if not draft.values.has_values:
        raise ValueError("there are no plan timing values to confirm")
    if confirmed_at.tzinfo is None or confirmed_at.utcoffset() is None:
        raise ValueError("confirmation time requires a timezone")
    return replace(
        draft, version=draft.version + 1, confirmed_by=authorized_editor_id, confirmed_at=confirmed_at.astimezone(UTC),
    )


def purchase_limit(
    *,
    required_on_site: date | None,
    lead_days: int | None,
    confirmed_at: datetime | None,
    confirmed_by: UUID | None,
    evidence_origin: ProcurementTimingOrigin | None = None,
    evidence_ref: str | None = None,
) -> DeadlineValue | None:
    """«Comprar antes de»: la fecha en obra menos el plazo acreditado, solo si está confirmado.

    Sin fecha en obra, sin plazo o sin confirmación no hay límite: se devuelve ``None`` y la
    pantalla dice «sin fecha confirmada», nunca un cero ni una fecha inventada. El origen de
    la evidencia es el del orden del recorrido cuando consta; si no, la propia confirmación
    del usuario. Una estimación de C2Pro se marca como tal y no cuenta como límite firme.
    """

    if required_on_site is None or lead_days is None or confirmed_at is None or confirmed_by is None:
        return None
    if type(lead_days) is not int or lead_days < 0:
        raise ValueError("the approved lead time requires nonnegative calendar days")
    if confirmed_at.tzinfo is None or confirmed_at.utcoffset() is None:
        raise ValueError("confirmation time requires a timezone")
    origin = evidence_origin or ProcurementTimingOrigin.USER_CONFIRMED
    reference = (evidence_ref or "").strip() or f"confirmación de plazo {confirmed_at.astimezone(UTC).isoformat()}"
    return DeadlineValue(
        value=required_on_site - timedelta(days=lead_days),
        sources=(TimingEvidence(origin=origin, source_ref=reference),),
    )
