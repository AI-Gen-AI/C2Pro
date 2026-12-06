"""WP7 sequential execution policy. Real product binding must implement PilotRuntime."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Protocol

from .scoring import Control, Finding, score_controls, score_problems


class BudgetDecision(str, Enum):
    ALLOW = "ALLOW"
    PAUSE = "FOUNDER_DECISION"
    BLOCK = "BLOCK"


def money(value: Decimal | None) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError("unverified spend or estimate")
    return value


def budget_decision(spent: Decimal | None, estimate: Decimal | None) -> BudgetDecision:
    total = money(spent) + money(estimate)
    if total > Decimal(15):
        return BudgetDecision.BLOCK
    if total >= Decimal(12):
        return BudgetDecision.PAUSE
    return BudgetDecision.ALLOW


@dataclass(frozen=True, repr=False)
class Experiment:
    experiment_id: str
    document_id: str
    project_id: str
    revision_id: str
    profile: str
    oracle_kind: str
    runs: int = 3

    def __post_init__(self):
        if not all(
            isinstance(v, str) and v.strip()
            for v in (
                self.experiment_id,
                self.document_id,
                self.project_id,
                self.revision_id,
                self.profile,
            )
        ):
            raise ValueError("missing experiment identity")
        if type(self.runs) is not int or self.runs < 1:
            raise ValueError("invalid run count")
        if self.oracle_kind not in ("controls", "problems"):
            raise ValueError("invalid oracle kind")


@dataclass(frozen=True, repr=False)
class RunResult:
    run_id: str
    document_id: str
    revision_id: str
    complete: bool
    findings: tuple[Finding, ...]
    cost_usd: Decimal
    seconds: float
    rejected: int
    capped: int
    project_id: str
    generation: int
    engine: str


class PilotRuntime(Protocol):
    """No provider calls here: bind to the actual product path and persisted ledger."""

    def lock(self, experiment: Experiment) -> AbstractContextManager[None]: ...
    def preflight(self, experiment: Experiment) -> None: ...
    def spent(self, experiment: Experiment) -> Decimal | None: ...
    def estimate(self, experiment: Experiment, ordinal: int) -> Decimal | None: ...
    def execute(self, experiment: Experiment, ordinal: int) -> RunResult: ...


@dataclass(frozen=True)
class ExperimentReport:
    state: str
    runs: tuple[dict[str, int | float | str | None], ...]
    worst: dict[str, dict[str, int | float | str | None]] | None


def aggregate_worst(rows: list[dict], expected: int) -> dict | None:
    if len(rows) != expected or not all(row["complete"] for row in rows):
        return None
    low = (
        "presence_correct",
        "located",
        "critical_covered",
        "figures_correct",
        "problems_detected",
        "citation_verified_pct",
    )
    high = (
        "false_critical_controls",
        "false_critical_absences",
        "invented_critical_findings",
        "unmatched_critical_findings",
        "presence_unknown",
        "presence_conflicting",
        "location_candidates",
        "problem_candidates",
        "ambiguous_findings",
        "figures_wrong",
        "figures_pending",
        "cost_usd",
        "seconds",
        "rejected",
        "capped",
    )
    worst = {}
    for key in low + high:
        available = [row for row in rows if key in row and row[key] is not None]
        if len(available) != expected:
            if any(key in row for row in rows):
                worst[key] = {"value": None, "run": None}
            continue
        selected = (min if key in low else max)(available, key=lambda row: row[key])
        worst[key] = {"value": selected[key], "run": selected["run"]}
    return worst


def run_experiment(
    runtime: PilotRuntime,
    experiment: Experiment,
    oracle: tuple[Control, ...],
    private_sink: Callable[[int, RunResult], None] | None = None,
) -> ExperimentReport:
    if not oracle or len({c.key for c in oracle}) != len(oracle):
        raise ValueError("invalid oracle")
    rows = []
    seen = set()
    generations = set()
    scorer = score_controls if experiment.oracle_kind == "controls" else score_problems
    with runtime.lock(experiment):
        runtime.preflight(experiment)
        for ordinal in range(1, experiment.runs + 1):
            try:
                before = money(runtime.spent(experiment))
                estimate = money(runtime.estimate(experiment, ordinal))
                decision = budget_decision(before, estimate)
            except ValueError:
                return ExperimentReport("UNVERIFIED_BUDGET", tuple(rows), None)
            if decision != BudgetDecision.ALLOW:
                return ExperimentReport(decision.value, tuple(rows), None)
            result = runtime.execute(experiment, ordinal)
            if (
                not result.run_id
                or result.run_id in seen
                or result.document_id != experiment.document_id
                or result.revision_id != experiment.revision_id
                or result.project_id != experiment.project_id
                or result.engine != "review_global_v1"
                or type(result.generation) is not int
                or result.generation < 1
                or result.generation in generations
            ):
                raise ValueError("run identity mismatch")
            seen.add(result.run_id)
            generations.add(result.generation)
            cost = money(result.cost_usd)
            after = money(runtime.spent(experiment))
            if after < before + cost:
                raise ValueError("ledger does not cover run spend")
            if private_sink is not None:
                private_sink(ordinal, result)
            metrics = scorer(oracle, result.findings)
            n = metrics["citations_total"]
            rows.append(
                dict(
                    metrics,
                    run=ordinal,
                    complete=int(result.complete),
                    cost_usd=float(cost),
                    seconds=result.seconds,
                    rejected=result.rejected,
                    capped=result.capped,
                    citation_verified_pct=100 * metrics["citations_verified"] / n
                    if n
                    else None,
                )
            )
            if not result.complete:
                return ExperimentReport("INCOMPLETE", tuple(rows), None)
            if after > Decimal(15):
                return ExperimentReport("BUDGET_BREACH", tuple(rows), None)
            if after >= Decimal(12) and ordinal < experiment.runs:
                return ExperimentReport("FOUNDER_DECISION", tuple(rows), None)
    return ExperimentReport(
        "COMPLETE", tuple(rows), aggregate_worst(rows, experiment.runs)
    )
