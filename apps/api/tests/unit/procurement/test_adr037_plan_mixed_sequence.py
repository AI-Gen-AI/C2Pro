from dataclasses import replace
from datetime import date

from src.procurement.domain.package_deadlines import (
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)
from src.procurement.domain.plan_buy_by import (
    MixedRelationship,
    SubcontractPath,
    SupplyPath,
    mixed_buy_by,
)
from src.procurement.domain.plan_mixed_sequence import (
    MixedStep,
    VerifiedMixedSequence,
    dependent_mixed_buy_by,
)

SOURCE = TimingEvidence(ProcurementTimingOrigin.APPROVED_SOURCE, "schedule:act-1")
USER = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "sequence:2")
ESTIMATE = TimingEvidence(ProcurementTimingOrigin.C2PRO_ESTIMATE, "estimate:3")
SITE = OnSiteDate(date(2027, 1, 15), SOURCE)
EXEC = OnSiteDate(date(2027, 1, 19), SOURCE)


def _step(key, days, parents=()):
    return MixedStep(key, ProcurementDuration(days, USER), parents)


SEQUENCE = VerifiedMixedSequence(
    (_step("shared_cycle", 2), _step("fabrication", 5, ("shared_cycle",)),
     _step("transport", 3, ("fabrication",)), _step("mobilization", 4, ("shared_cycle", "transport"))),
    "transport", "mobilization", USER,
)


def _resolve(sequence=SEQUENCE, onsite=SITE, execution=EXEC):
    return dependent_mixed_buy_by(onsite=onsite, execution_start=execution, sequence=sequence)


def test_shared_cycle_is_counted_once_in_the_longest_verified_path():
    supply = _resolve(execution=replace(EXEC, value=date(2027, 1, 20)))
    assert (supply.limit.value, supply.lead_days) == (date(2027, 1, 5), 10)
    execution = _resolve(execution=replace(EXEC, value=date(2027, 1, 18)))
    assert (execution.limit.value, execution.lead_days) == (date(2027, 1, 4), 14)
    both = _resolve()
    assert both.limit.value == date(2027, 1, 5) and both.lead_days is None
    assert both.limit.sources == (SOURCE, USER)


def test_sequence_gaps_and_unverified_dates_fail_closed():
    assert _resolve(sequence=None).missing_inputs == ("verified_mixed_sequence",)
    assert _resolve(onsite=None).missing_inputs == ("verified_mixed_anchors",)
    # Una etapa estimada no bloquea: da plazo marcado como estimado, nunca firme.
    estimate = replace(SEQUENCE.steps[0], duration=ProcurementDuration(5, ESTIMATE))
    estimado = _resolve(replace(SEQUENCE, steps=(estimate, *SEQUENCE.steps[1:])))
    assert estimado.limit is not None and estimado.limit.is_estimate
    # Sin orden guardado de la etapa sí se abstiene.
    sin_orden = replace(SEQUENCE.steps[0], predecessors=None)
    assert _resolve(replace(SEQUENCE, steps=(sin_orden, *SEQUENCE.steps[1:]))).missing_inputs == ("unverified_mixed_step",)
    assert _resolve(replace(SEQUENCE, steps=(*SEQUENCE.steps, _step("loose", 1)))).missing_inputs == ("unanchored_mixed_step",)


def test_cycle_duplicate_unknown_parent_and_missing_dependency_fail_closed():
    for first in (_step("shared_cycle", 2, ("mobilization",)), _step("shared_cycle", 2, ("unknown",)),
                  _step("shared_cycle", 2, ("transport", "transport"))):
        assert _resolve(replace(SEQUENCE, steps=(first, *SEQUENCE.steps[1:]))).missing_inputs == ("invalid_mixed_sequence",)
    assert _resolve(replace(SEQUENCE, steps=(SEQUENCE.steps[0], *SEQUENCE.steps))).limit is None
    disconnected = replace(SEQUENCE, steps=(*SEQUENCE.steps[:-1], _step("mobilization", 4)))
    assert _resolve(disconnected).missing_inputs == ("unverified_mixed_dependency",)


def test_dependent_dispatch_uses_verified_sequence_and_preserves_relationship_evidence():
    relationship = TimingEvidence(ProcurementTimingOrigin.USER_CONFIRMED, "mixed:confirmed")
    result = mixed_buy_by(
        SupplyPath(needed_on_site=SITE), SubcontractPath(execution_start=EXEC),
        relationship=MixedRelationship.DEPENDENT, relationship_evidence=relationship, sequence=SEQUENCE,
    )
    assert result.limit.value == date(2027, 1, 5)
    assert result.limit.sources == (SOURCE, USER, relationship)


def test_parallel_branches_are_resolved_by_the_longest_one_not_the_sum():
    # Dos ramas hermanas del ciclo compartido: fabricación→transporte (2+5+3) y movilización (2+4).
    # El plazo lo fija la rama más larga; sumar las dos daría un límite falso.
    parallel = VerifiedMixedSequence(
        (_step("shared_cycle", 2), _step("fabrication", 5, ("shared_cycle",)),
         _step("transport", 3, ("fabrication",)), _step("mobilization", 4, ("shared_cycle",))),
        "transport", "mobilization", USER,
    )
    result = _resolve(sequence=parallel, onsite=OnSiteDate(date(2027, 1, 15), SOURCE),
                      execution=OnSiteDate(date(2027, 1, 30), SOURCE))
    assert (result.limit.value, result.lead_days) == (date(2027, 1, 5), 10)


def test_a_date_that_would_overflow_fails_closed_instead_of_wrapping():
    result = _resolve(onsite=OnSiteDate(date.min, SOURCE), execution=OnSiteDate(date.min, SOURCE))
    assert result.limit is None and result.missing_inputs == ("buy_by_out_of_range",)
