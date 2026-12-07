from contextlib import nullcontext
from decimal import Decimal

import pytest
from evals.review_engine.runner import (
    BudgetDecision,
    Experiment,
    RunResult,
    budget_decision,
    run_experiment,
)
from evals.review_engine.scoring import (
    Citation,
    Control,
    Finding,
    Presence,
    location,
    overlap,
    score_controls,
    score_problems,
)

pytestmark = pytest.mark.unit


def test_overlap_threshold_and_repeated_tokens():
    assert overlap("alpha beta gamma delta", "x alpha beta gamma delta y")
    assert not overlap("alpha beta gamma delta", "beta alpha")  # short anchor: order and wholeness
    assert not overlap("alpha beta gamma delta", "alpha alpha alpha")
    assert overlap("CONTRACT caf\u00e9", "contract cafe\u0301")
    assert overlap("completion", "comple-\ntion")
    assert not overlap("", "anything")


def test_location_candidate_not_verified_until_human_confirms():
    c = Control("A", True, False, "alpha beta gamma", "3.1", 4)
    citation = Citation("unrelated", True, "3.1", 5)
    assert location(c, Finding("1", "A", Presence.PRESENT, False, (citation,))) == "candidate"
    f = Finding("1", "A", Presence.PRESENT, False, (citation,), confirmed_controls=frozenset({"A"}))
    assert location(c, f) == "verified"
    unverified = Citation("alpha beta gamma", False)
    assert location(c, Finding("2", "A", Presence.PRESENT, False, (unverified,))) == "none"


def test_control_metrics_separate_and_duplicate_coverage():
    controls = (
        Control("A", True, True, "alpha beta gamma delta", "2", 5, "12"),
        Control("B", False, False),
        Control("C", True, False),
        Control("D", False, True),
    )
    cite = Citation("see alpha beta gamma delta here", True, "2", 5)  # short anchor: whole phrase
    findings = (
        Finding("1", "A", Presence.PRESENT, True, (cite,), figures_match=True),
        Finding("2", "A", Presence.PRESENT, True, (cite,)),
        Finding("3", "C", Presence.ABSENT, True),
        Finding("4", "D", Presence.ABSENT, True, (Citation("verified", True),)),
        Finding("5", None, Presence.UNKNOWN, True, false=True),
    )
    m = score_controls(
        controls, findings, (("A", "CON_RIESGO"), ("C", "AUSENTE"), ("D", "AUSENTE"))
    )
    assert m["presence_correct"] == 2 and m["presence_unknown"] == 1
    assert m["located"] == 1 and m["critical_covered"] == 2
    assert m["false_critical_controls"] == 1 and m["false_critical_absences"] == 1
    assert m["invented_critical_findings"] == 2 and m["unmatched_critical_findings"] == 1
    assert m["figures_correct"] == 1


def test_conflict_and_false_never_credit():
    controls = (Control("A", True, True, "alpha"), Control("B", True, False, "beta"))
    findings = (
        Finding("1", "A", Presence.PRESENT, True, (Citation("alpha", True),)),
        Finding("2", "A", Presence.ABSENT, True),
        Finding("3", "B", Presence.PRESENT, True, (Citation("beta", True),), false=True),
    )
    m = score_controls(controls, findings, (("A", "CONFORME"), ("A", "AUSENTE")))
    assert m["presence_correct"] == 0 and m["presence_conflicting"] == 1
    assert m["located"] == 1 and m["false_critical_controls"] == 1


def test_problem_match_ambiguity_and_dedup():
    problems = (Control("A", True, False, "one two"), Control("B", True, False, "red blue"))
    findings = (
        Finding("1", None, Presence.UNKNOWN, False, (Citation("one red", True),)),
        Finding("2", None, Presence.UNKNOWN, False, (Citation("one two", True),)),
        Finding("3", None, Presence.UNKNOWN, False, (Citation("one two", True),)),
    )
    result = score_problems(problems, findings)
    # "one red" matches neither short anchor as a phrase; duplicates count once.
    assert result["problems_detected"] == 1 and result["ambiguous_findings"] == 0


def test_finding_covering_two_problems_detects_both_and_is_flagged():
    problems = (Control("A", True, False, "one two"), Control("B", True, False, "red blue"))
    findings = (Finding("1", None, Presence.UNKNOWN, False, (Citation("x one two y red blue", True),)),)
    result = score_problems(problems, findings)
    assert result["problems_detected"] == 2 and result["ambiguous_findings"] == 1


def test_short_anchor_of_common_words_does_not_match_scattered_words():
    problems = (Control("A", True, False, "the Contractor shall"),)
    scattered = Finding("1", None, Presence.UNKNOWN, False, (Citation("shall the Employer pay the Contractor", True),))
    assert score_problems(problems, (scattered,))["problems_detected"] == 0
    phrase = Finding("2", None, Presence.UNKNOWN, False, (Citation("Then the Contractor shall pay.", True),))
    assert score_problems(problems, (phrase,))["problems_detected"] == 1


def test_long_anchor_needs_an_ordered_run_of_half_its_words():
    anchor = "the contract price shall be paid in instalments upon achievement of milestones"
    problems = (Control("A", True, False, anchor),)
    run = Finding("1", None, Presence.UNKNOWN, False, (Citation("shall be paid in instalments upon achievement", True),))
    shuffled = Finding("2", None, Presence.UNKNOWN, False, (Citation("milestones achievement upon instalments in paid be shall", True),))
    assert score_problems(problems, (run,))["problems_detected"] == 1
    assert score_problems(problems, (shuffled,))["problems_detected"] == 0


@pytest.mark.parametrize(
    "spent,estimate,expected",
    [
        ("11", ".99", BudgetDecision.ALLOW),
        ("11", "1", BudgetDecision.PAUSE),
        ("12", "0", BudgetDecision.PAUSE),
        ("14", "1", BudgetDecision.PAUSE),
        ("14", "1.01", BudgetDecision.BLOCK),
    ],
)
def test_budget_boundaries(spent, estimate, expected):
    assert budget_decision(Decimal(spent), Decimal(estimate)) == expected


@pytest.mark.parametrize("value", [None, Decimal("-1"), Decimal("NaN"), Decimal("Infinity")])
def test_budget_unknown_fails_closed(value):
    with pytest.raises(ValueError):
        budget_decision(value, Decimal("1"))


class SyntheticRuntime:
    def __init__(self, initial=Decimal(0), incomplete=False):
        self.total = initial
        self.incomplete = incomplete
        self.calls = 0

    def lock(self, experiment):
        return nullcontext()

    def preflight(self, experiment):
        assert experiment.document_id == "document"

    def spent(self, experiment):
        return self.total

    def estimate(self, experiment, ordinal):
        return Decimal("1")

    def execute(self, experiment, ordinal):
        self.calls += 1
        self.total += Decimal(".5")
        findings = (
            Finding(str(ordinal), "A", Presence.PRESENT, False, (Citation("alpha", ordinal != 2),)),
        )
        return RunResult(
            str(ordinal),
            "document",
            "revision",
            not self.incomplete,
            findings,
            Decimal(".5"),
            float(ordinal),
            0,
            ordinal,
            "project",
            ordinal,
            "review_global_v1",
            (("A", "CONFORME"),),
        )


def experiment():
    return Experiment("synthetic", "document", "project", "revision", "profile", "controls")


def test_worst_run_by_metric_no_average():
    runtime = SyntheticRuntime()
    report = run_experiment(runtime, experiment(), (Control("A", True, False, "alpha"),))
    assert runtime.calls == 3 and report.state == "COMPLETE"
    assert report.worst["located"] == {"value": 0, "run": 2}
    assert report.worst["citation_verified_pct"] == {"value": 0.0, "run": 2}
    assert report.worst["seconds"] == {"value": 3.0, "run": 3}
    assert report.worst["capped"] == {"value": 3, "run": 3}


def test_projected_pause_and_partial_no_worst():
    runtime = SyntheticRuntime(Decimal("11"))
    report = run_experiment(runtime, experiment(), (Control("A", True, False),))
    assert runtime.calls == 0 and report.state == "FOUNDER_DECISION"
    runtime = SyntheticRuntime(incomplete=True)
    report = run_experiment(runtime, experiment(), (Control("A", True, False),))
    assert runtime.calls == 1 and report.state == "INCOMPLETE" and report.worst is None


def test_replayed_generation_is_not_independent():
    from dataclasses import replace

    class ReplayRuntime(SyntheticRuntime):
        def execute(self, experiment, ordinal):
            return replace(super().execute(experiment, ordinal), generation=1)

    with pytest.raises(ValueError, match="identity mismatch"):
        run_experiment(ReplayRuntime(), experiment(), (Control("A", True, False),))


def test_ledger_must_account_for_charge():
    class MissingChargeRuntime(SyntheticRuntime):
        def spent(self, experiment):
            return Decimal(0)

    with pytest.raises(ValueError, match="ledger does not cover"):
        run_experiment(MissingChargeRuntime(), experiment(), (Control("A", True, False),))


def test_private_sink_called_for_each_run():
    captured = []
    run_experiment(
        SyntheticRuntime(),
        experiment(),
        (Control("A", True, False),),
        private_sink=lambda ordinal, result: captured.append((ordinal, result.run_id)),
    )
    assert captured == [(1, "1"), (2, "2"), (3, "3")]
