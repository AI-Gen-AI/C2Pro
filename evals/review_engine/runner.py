"""WP7 sequential execution policy. Real product binding must implement PilotRuntime."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from .budget import BudgetDecision, budget_decision, money
from .json_input import CONTROL_IDS, JsonRun, read_run
from .scoring import Control, Finding, score_controls, score_problems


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
    coverage: tuple[tuple[str, str], ...] = ()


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
            metrics = (
                score_controls(oracle, result.findings, result.coverage)
                if experiment.oracle_kind == "controls"
                else score_problems(oracle, result.findings)
            )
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


def score_json_runs(
    paths: tuple[Path, ...],
    private_root: Path,
    oracle: tuple[Control, ...],
    oracle_kind: str,
    expected: int = 3,
    private_sink: Callable[[int, JsonRun], None] | None = None,
) -> ExperimentReport:
    """Score only producer JSON. Never launch, rerun or call a model."""
    if (
        expected < 1
        or len(paths) > expected
        or oracle_kind not in ("controls", "problems")
    ):
        raise ValueError("invalid experiment configuration")
    if not oracle or len({c.key for c in oracle}) != len(oracle):
        raise ValueError("invalid oracle")
    if oracle_kind == "controls" and {c.key for c in oracle} != CONTROL_IDS:
        raise ValueError("expected the 20 EPC controls")
    runs = sorted(
        (read_run(path, private_root) for path in paths), key=lambda r: r.ordinal
    )
    ids = {r.run_id for r in runs}
    ordinals = {r.ordinal for r in runs}
    # Each UI upload has a fresh revision. Group by logical case/experiment,
    # never by the product's physical document identity.
    identities = {(r.experiment_id, r.profile) for r in runs}
    revisions = {r.revision_id for r in runs}
    if (
        len(ids) != len(runs)
        or len(ordinals) != len(runs)
        or len(revisions) != len(runs)
        or len(identities) > 1
        or any(r.ordinal > expected for r in runs)
    ):
        raise ValueError("inconsistent experiment or duplicate run")
    rows = []
    for r in runs:
        metrics = (
            score_controls(oracle, r.findings, r.coverage)
            if oracle_kind == "controls"
            else score_problems(oracle, r.findings)
        )
        if private_sink is not None:
            private_sink(r.ordinal, r)
        n = metrics["citations_total"]
        rows.append(
            dict(
                metrics,
                run=r.ordinal,
                complete=int(r.complete),
                cost_usd=float(r.cost_usd),
                seconds=r.seconds,
                rejected=r.rejected,
                capped=r.capped,
                citation_verified_pct=100 * metrics["citations_verified"] / n
                if n
                else None,
            )
        )
    complete = len(rows) == expected and all(row["complete"] for row in rows)
    return ExperimentReport(
        "COMPLETE" if complete else "INCOMPLETE",
        tuple(rows),
        aggregate_worst(rows, expected),
    )
