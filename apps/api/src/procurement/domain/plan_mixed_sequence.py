"""Explicit dependencies for mixed purchasing paths, shared steps counted once per path."""

from dataclasses import dataclass
from datetime import timedelta
from graphlib import CycleError, TopologicalSorter

from src.procurement.domain.package_deadlines import (
    BuyBy,
    DeadlineValue,
    OnSiteDate,
    ProcurementDuration,
    ProcurementTimingOrigin,
    TimingEvidence,
)


@dataclass(frozen=True, slots=True)
class MixedStep:
    key: str
    duration: ProcurementDuration | None
    # Empty means the approved sequence starts here. None means unknown.
    predecessors: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class VerifiedMixedSequence:
    """Exact adapter-verified complete sequence and finish for each of the two anchors."""

    steps: tuple[MixedStep, ...]
    supply_finish: str
    subcontract_finish: str
    order_evidence: TimingEvidence


def _gap(reason: str) -> BuyBy:
    return BuyBy(missing_inputs=(reason,))


def _ancestors(graph: dict[str, tuple[str, ...]], finish: str) -> set[str]:
    visited: set[str] = set()
    pending = [finish]
    while pending:
        step = pending.pop()
        if step not in visited:
            visited.add(step)
            pending.extend(graph[step])
    return visited


def dependent_mixed_buy_by(
    *, onsite: OnSiteDate | None, execution_start: OnSiteDate | None, sequence: VerifiedMixedSequence | None,
) -> BuyBy:
    if sequence is None or sequence.order_evidence.origin == ProcurementTimingOrigin.C2PRO_ESTIMATE:
        return _gap("verified_mixed_sequence")
    if (onsite is None or execution_start is None or onsite.evidence.origin == ProcurementTimingOrigin.C2PRO_ESTIMATE
            or execution_start.evidence.origin == ProcurementTimingOrigin.C2PRO_ESTIMATE):
        return _gap("verified_mixed_anchors")
    steps = {step.key: step for step in sequence.steps}
    endpoints = (sequence.supply_finish, sequence.subcontract_finish)
    if len(steps) != len(sequence.steps) or any(not key.strip() for key in steps) or set(endpoints) - steps.keys():
        return _gap("invalid_mixed_sequence")
    graph: dict[str, tuple[str, ...]] = {}
    for key, step in steps.items():
        if step.duration is None or step.duration.evidence.origin == ProcurementTimingOrigin.C2PRO_ESTIMATE or step.predecessors is None:
            return _gap("unverified_mixed_step")
        predecessors = step.predecessors
        if set(predecessors) - steps.keys() or len(set(predecessors)) != len(predecessors):
            return _gap("invalid_mixed_sequence")
        graph[key] = predecessors
    try:
        ordered = list(TopologicalSorter(graph).static_order())
    except CycleError:
        return _gap("invalid_mixed_sequence")
    totals: dict[str, int] = {}
    for key in ordered:
        duration = steps[key].duration
        assert duration is not None
        totals[key] = duration.calendar_days + max((totals[parent] for parent in graph[key]), default=0)
    supply, subcontract = endpoints
    supply_chain = _ancestors(graph, supply)
    subcontract_chain = _ancestors(graph, subcontract)
    if supply_chain | subcontract_chain != steps.keys():
        return _gap("unanchored_mixed_step")
    if not supply_chain & subcontract_chain:
        return _gap("unverified_mixed_dependency")
    sources = [onsite.evidence, execution_start.evidence, sequence.order_evidence]
    for key in ordered:
        duration = steps[key].duration
        assert duration is not None
        sources.append(duration.evidence)
    try:
        candidates = (
            (onsite.value - timedelta(days=totals[supply]), totals[supply]),
            (execution_start.value - timedelta(days=totals[subcontract]), totals[subcontract]),
        )
    except OverflowError:
        return _gap("buy_by_out_of_range")
    first = min(value for value, _ in candidates)
    lengths = {days for value, days in candidates if value == first}
    limit = DeadlineValue(first, tuple(dict.fromkeys(sources)))
    if len(lengths) != 1:
        return BuyBy(limit, missing_inputs=("unique_controlling_path_duration",))
    return BuyBy(limit, lengths.pop())
