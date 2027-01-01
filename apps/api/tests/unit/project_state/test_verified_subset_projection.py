"""JV1 founder decision: project the VERIFIED SUBSET, never block on risks.

Pure unit coverage (no SQL). Real-PostgreSQL coverage lives in
tests/integration/test_trusted_projection_recovery.py.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest

from src.analysis.adapters.graph import project_graph
from src.analysis.domain.contracts import DocumentArtifact, RiskItem
from src.health.application.risk_scorer import score_risk_dimension
from src.project_state.application.materialize_trusted_state import (
    materialize_trusted_state_if_absent,
)
from src.project_state.application.trusted_artifact_projector import (
    TrustedRevisionBundle,
    build_trusted_state_candidate,
)
from tests.unit.project_state.test_trusted_artifact_projector import (
    _DOC,
    _OTHER,
    _PROJECT,
    _QUOTE,
    _REV,
    _TENANT,
    _FakeCanonicalRepository,
    _source,
)


def _risk(title: str, quote: str | None, status: str) -> RiskItem:
    return RiskItem(
        title=title,
        description=title,
        category="SCHEDULE",
        source_quote=quote,
        source_quote_status=status,
        clause_ref="8.2",
    )


def _bundle(risks: list[RiskItem], sources: tuple = ()) -> TrustedRevisionBundle:
    return TrustedRevisionBundle(
        artifact=DocumentArtifact(
            document_id=str(_DOC),
            document_revision_id=str(_REV),
            doc_type="contract",
            extracted_risks=risks,
            confidence_score=0.9,
        ),
        source_clauses=sources or (_source(),),
        trust_state="trusted",
        lifecycle_status="active",
    )


MIXED = [
    _risk("verified", _QUOTE, "VERIFIED"),
    _risk("not found", None, "NOT_FOUND_IN_DOCUMENT"),
    _risk("quote nowhere", "text that is in no physical clause", "VERIFIED"),
]


def test_mixed_contract_projects_only_the_verified_anchored_subset() -> None:
    candidate = build_trusted_state_candidate(
        project_id=_PROJECT, tenant_id=_TENANT, bundles=[_bundle(MIXED)]
    )
    assert candidate is not None
    assert [r.payload.title for r in candidate.state.risks] == ["verified"]
    coverage = candidate.coverage
    assert coverage.status == "partial"
    assert (coverage.extracted, coverage.included, coverage.excluded) == (3, 1, 2)
    assert coverage.excluded_by_reason == {"no_anchor": 1, "unverified_quote": 1}
    assert {e.title for e in coverage.excluded_risks} == {"not found", "quote nowhere"}
    # Anchoring rule for the included risk is unchanged: one physical clause.
    assert candidate.state.risks[0].evidence[0].ref_id == str(candidate.state.clauses[0].entity_id)


def test_ambiguous_anchor_is_excluded_not_guessed() -> None:
    twin = (_source(_QUOTE, code="8.2"), _source(_QUOTE + " Duplicate.", code="8.3"))
    candidate = build_trusted_state_candidate(
        project_id=_PROJECT,
        tenant_id=_TENANT,
        bundles=[_bundle([_risk("dup", _QUOTE, "VERIFIED")], twin)],
    )
    assert candidate is not None and candidate.state.risks == []
    assert candidate.coverage.excluded_by_reason == {"ambiguous_anchor": 1}
    assert candidate.coverage.status == "insufficient"


def test_all_verified_is_complete_coverage() -> None:
    candidate = build_trusted_state_candidate(
        project_id=_PROJECT,
        tenant_id=_TENANT,
        bundles=[_bundle([_risk("ok", _QUOTE, "VERIFIED")])],
    )
    assert candidate is not None and candidate.coverage.status == "complete"
    assert candidate.coverage.excluded == 0


@pytest.mark.asyncio
async def test_subset_state_is_persisted_and_outcome_carries_coverage() -> None:
    repo = _FakeCanonicalRepository()
    outcome = await materialize_trusted_state_if_absent(
        project_id=_PROJECT, tenant_id=_TENANT, bundles=[_bundle(MIXED)], repository=repo
    )
    assert outcome.status == "created"
    assert outcome.risk_count == 1 and outcome.rejected_unverified_risks == 2
    assert outcome.coverage is not None and outcome.coverage.status == "partial"
    assert repo.state is not None and len(repo.state.risks) == 1


def _null_revision_clause():
    clause = _source(_OTHER, code="9.1")
    return clause.__class__(**{**clause.__dict__, "revision_id": None})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sources", "reason"),
    [
        ((), "no_revision_bound_clauses"),
        ((_source(), _null_revision_clause()), "missing_clause_source_revision"),
    ],
)
async def test_true_source_blocks_remain_blocked_with_a_reason(sources, reason) -> None:
    repo = _FakeCanonicalRepository()
    bundle = TrustedRevisionBundle(
        artifact=_bundle(MIXED).artifact,
        source_clauses=sources,
        trust_state="trusted",
        lifecycle_status="active",
    )
    outcome = await materialize_trusted_state_if_absent(
        project_id=_PROJECT, tenant_id=_TENANT, bundles=[bundle], repository=repo
    )
    assert outcome.status == "source_provenance_unavailable"
    assert outcome.block_reason == reason
    assert repo.state is None


@pytest.mark.asyncio
async def test_one_bundle_without_physical_clauses_blocks_the_project() -> None:
    other_doc, other_rev = uuid4(), uuid4()
    empty = TrustedRevisionBundle(
        artifact=_bundle(MIXED).artifact.model_copy(
            update={"document_id": str(other_doc), "document_revision_id": str(other_rev)}
        ),
        source_clauses=(),
        trust_state="trusted",
        lifecycle_status="active",
    )
    outcome = await materialize_trusted_state_if_absent(
        project_id=_PROJECT,
        tenant_id=_TENANT,
        bundles=[_bundle(MIXED), empty],
        repository=_FakeCanonicalRepository(),
    )
    assert outcome.status == "source_provenance_unavailable"
    assert outcome.block_reason == "bundle_without_physical_clauses"


# -- Health: excluded risks are never absent risk -----------------------------


def _coverage(included: int, reasons: list[str]):
    from src.project_state.domain.coverage import ExcludedRisk, build_risk_coverage

    return build_risk_coverage(
        included=included,
        excluded=[
            ExcludedRisk(reason=r, document_id=_DOC, revision_id=_REV, title=f"t{i}")
            for i, r in enumerate(reasons)
        ],
    )


def _verified_risks():
    candidate = build_trusted_state_candidate(
        project_id=_PROJECT,
        tenant_id=_TENANT,
        bundles=[_bundle([_risk("ok", _QUOTE, "VERIFIED")])],
    )
    assert candidate is not None
    return candidate.state.risks


def test_scorer_partial_scores_subset_and_states_partial_coverage() -> None:
    risks = _verified_risks()
    full = score_risk_dimension(risks, assessment_ran=True)
    partial = score_risk_dimension(
        risks, assessment_ran=True, coverage=_coverage(1, ["unverified_quote", "no_anchor"])
    )
    assert partial.score == full.score and partial.score is not None
    assert partial.confidence < full.confidence
    assert partial.missing_data and partial.missing_data[0].startswith("partial risk coverage")
    assert "1 of 3" in partial.missing_data[0]


def test_scorer_zero_verified_is_insufficient_not_clean() -> None:
    sig = score_risk_dimension([], assessment_ran=True, coverage=_coverage(0, ["unverified_quote"]))
    assert sig.score is None and sig.null_reason is not None
    assert sig.missing_data[0].startswith("insufficient risk coverage")
    # zero extracted risks is not a clean assessment either under coverage
    none = score_risk_dimension([], assessment_ran=True, coverage=_coverage(0, []))
    assert none.score is None


def test_scorer_complete_coverage_is_unchanged() -> None:
    risks = _verified_risks()
    assert score_risk_dimension(risks, assessment_ran=True, coverage=_coverage(1, [])) == (
        score_risk_dimension(risks, assessment_ran=True)
    )


def _health_state(candidate, coverage, status="created"):
    artifact = _bundle(MIXED).artifact
    return {
        "project_id": _PROJECT,
        "tenant_id": _TENANT,
        "artifacts": [artifact],
        "canonical_project_state": candidate.state,
        "canonical_materialization_status": status,
        "canonical_risk_coverage": coverage,
    }


def test_health_node_exposes_partial_coverage_additively() -> None:
    candidate = build_trusted_state_candidate(
        project_id=_PROJECT, tenant_id=_TENANT, bundles=[_bundle(MIXED)]
    )
    out = project_graph.health(_health_state(candidate, candidate.coverage))
    vector = out["health_result"]
    assert vector["risk_coverage"]["status"] == "partial"
    assert vector["risk_coverage"]["excluded"] == 2
    assert {e["reason"] for e in vector["risk_coverage"]["excluded_risks"]} == {
        "no_anchor",
        "unverified_quote",
    }
    risk = next(d for d in vector["dimensions"] if d["dimension"] == "risk")
    assert risk["score"] is not None
    assert risk["missing_data"][0].startswith("partial risk coverage")
    assert "canonical state withheld" not in " ".join(risk["missing_data"])


def test_health_node_all_unverified_has_no_fake_score() -> None:
    candidate = build_trusted_state_candidate(
        project_id=_PROJECT,
        tenant_id=_TENANT,
        bundles=[_bundle([_risk("x", None, "NOT_FOUND_IN_DOCUMENT")])],
    )
    out = project_graph.health(_health_state(candidate, candidate.coverage))
    vector = out["health_result"]
    risk = next(d for d in vector["dimensions"] if d["dimension"] == "risk")
    assert risk["score"] is None
    assert risk["missing_data"][0].startswith("insufficient risk coverage")
    assert vector["risk_coverage"]["status"] == "insufficient"


def test_health_node_true_block_still_says_withheld() -> None:
    out = project_graph.health(
        {
            "project_id": _PROJECT,
            "tenant_id": _TENANT,
            "artifacts": [_bundle(MIXED).artifact],
            "canonical_materialization_status": "source_provenance_unavailable",
        }
    )
    risk = next(d for d in out["health_result"]["dimensions"] if d["dimension"] == "risk")
    assert risk["score"] is None
    assert "canonical state withheld" in risk["missing_data"][0]
    assert out["health_result"]["risk_coverage"] is None


# -- Migration contract ------------------------------------------------------

_VERSIONS = Path(__file__).resolve().parents[3] / "alembic" / "versions"
_SUPABASE = Path(__file__).resolve().parents[5] / "supabase" / "migrations"


def test_blocked_state_migration_chain_and_supabase_parity() -> None:
    path = _VERSIONS / "20261219_0001_projection_blocked_state.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == ("20261219_0001", "20261208_0002")
    assert (_SUPABASE / module.SUPABASE_MIRROR).read_text(encoding="utf-8") == module.supabase_sql()
    sql = " ".join(module.UPGRADE_STATEMENTS)
    assert "'blocked'" in sql and "projection_detail jsonb" in sql
    assert "UPDATE" not in sql.upper()


def test_coverage_persistence_migration_chain_and_supabase_parity() -> None:
    path = _VERSIONS / "20261220_0001_project_state_risk_coverage.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == ("20261220_0001", "20261219_0001")
    assert (_SUPABASE / module.SUPABASE_MIRROR).read_text(encoding="utf-8") == module.supabase_sql()
    assert "risk_coverage jsonb NULL" in " ".join(module.UPGRADE_STATEMENTS)


def test_coverage_binding_detects_stale_and_missing_coverage() -> None:
    from src.project_state.domain.coverage_binding import resolve_coverage

    candidate = build_trusted_state_candidate(
        project_id=_PROJECT, tenant_id=_TENANT, bundles=[_bundle(MIXED)]
    )
    assert candidate is not None
    assert resolve_coverage(candidate.state).status == "partial"
    assert (
        resolve_coverage(candidate.state.model_copy(update={"risk_coverage": None})).status
        == "unknown"
    )
    moved = candidate.state.model_copy(update={"risks": []})
    assert resolve_coverage(moved).status == "unknown"
    # cross-state transplant of a (valid-looking) coverage is rejected
    other = build_trusted_state_candidate(
        project_id=_PROJECT,
        tenant_id=_TENANT,
        bundles=[_bundle([_risk("ok", _QUOTE, "VERIFIED")])],
    )
    transplanted = other.state.model_copy(update={"risk_coverage": candidate.state.risk_coverage})
    assert resolve_coverage(transplanted).status == "unknown"


@pytest.mark.asyncio
async def test_unchanged_state_without_bound_coverage_is_healed_not_rewritten() -> None:
    class Repo(_FakeCanonicalRepository):
        healed = None

        async def set_risk_coverage(self, project_id, tenant_id, coverage):
            self.healed = coverage

    bundle = _bundle(MIXED)
    candidate = build_trusted_state_candidate(
        project_id=_PROJECT, tenant_id=_TENANT, bundles=[bundle]
    )
    legacy = candidate.state.model_copy(update={"risk_coverage": None})
    repo = Repo(state=legacy)
    outcome = await materialize_trusted_state_if_absent(
        project_id=_PROJECT, tenant_id=_TENANT, bundles=[bundle], repository=repo
    )
    assert outcome.status == "unchanged"
    assert repo.healed == candidate.state.risk_coverage
    assert repo.state is legacy and repo.saves == 0  # entities never rewritten


def test_orm_round_trip_preserves_bound_coverage() -> None:
    from src.project_state.adapters.persistence.project_state_repository import (
        SqlAlchemyProjectStateRepository,
    )
    from src.project_state.domain.coverage_binding import resolve_coverage

    candidate = build_trusted_state_candidate(
        project_id=_PROJECT, tenant_id=_TENANT, bundles=[_bundle(MIXED)]
    )
    repo = SqlAlchemyProjectStateRepository(None)  # type: ignore[arg-type]
    state_orm, entities = repo._to_orm_rows(candidate.state)
    assert state_orm.risk_coverage["status"] == "partial"
    restored = repo._from_orm_rows((state_orm, entities))
    assert resolve_coverage(restored).status == "partial"


# -- G5 round 2: corrupt coverage and content-bound fingerprint ----------------


@pytest.mark.parametrize(
    "stored",
    [
        {"status": "bogus"},
        {"status": "partial"},  # required counts missing
        {"status": "partial", "extracted": "x", "included": 1, "excluded": 0},
        {"status": "partial", "extracted": -1, "included": 1, "excluded": 0},
        {"unexpected": 1},
        ["not", "a", "dict"],
        "garbage",
        5,
    ],
)
def test_corrupt_stored_coverage_resolves_unknown_and_never_raises(stored) -> None:
    from src.project_state.adapters.persistence.project_state_repository import (
        SqlAlchemyProjectStateRepository,
    )
    from src.project_state.domain.coverage_binding import resolve_coverage

    candidate = build_trusted_state_candidate(
        project_id=_PROJECT, tenant_id=_TENANT, bundles=[_bundle(MIXED)]
    )
    repo = SqlAlchemyProjectStateRepository(None)  # type: ignore[arg-type]
    state_orm, entities = repo._to_orm_rows(candidate.state)
    state_orm.risk_coverage = stored
    restored = repo._from_orm_rows((state_orm, entities))  # must not raise
    assert restored.risk_coverage is None
    assert resolve_coverage(restored).status == "unknown"


def _flip(state, *, status=None, quote=None, clause_text=None, anchor=None):
    risk = state.risks[0]
    payload = risk.payload.model_copy(
        update={
            **({"source_quote_status": status} if status else {}),
            **({"source_quote": quote} if quote else {}),
        }
    )
    changes = {"risks": [risk.model_copy(update={"payload": payload}), *state.risks[1:]]}
    if anchor:
        evidence = [risk.evidence[0].model_copy(update={"ref_id": anchor})]
        changes["risks"][0] = changes["risks"][0].model_copy(update={"evidence": evidence})
    if clause_text:
        changes["clauses"] = [
            state.clauses[0].model_copy(update={"text": clause_text}),
            *state.clauses[1:],
        ]
    return state.model_copy(update=changes)


@pytest.mark.parametrize(
    "mutation",
    [
        {"status": "NOT_FOUND_IN_DOCUMENT"},
        {"quote": "a different quote with identical ids"},
        {"clause_text": "same clause id but its content changed"},
        {"anchor": "00000000-0000-0000-0000-000000000001"},
    ],
    ids=["status_flipped", "quote_changed", "clause_content_changed", "anchor_changed"],
)
def test_same_ids_but_changed_evidence_makes_coverage_unknown(mutation) -> None:
    from src.project_state.domain.coverage_binding import resolve_coverage

    candidate = build_trusted_state_candidate(
        project_id=_PROJECT, tenant_id=_TENANT, bundles=[_bundle(MIXED)]
    )
    state = candidate.state
    assert resolve_coverage(state).status == "partial"
    tampered = _flip(state, **mutation)
    assert [r.entity_id for r in tampered.risks] == [r.entity_id for r in state.risks]
    assert resolve_coverage(tampered).status == "unknown"


def test_whitespace_only_quote_difference_does_not_change_the_fingerprint() -> None:
    from src.project_state.domain.coverage_binding import state_fingerprint

    state = build_trusted_state_candidate(
        project_id=_PROJECT, tenant_id=_TENANT, bundles=[_bundle(MIXED)]
    ).state
    spaced = _flip(
        state, quote="  " + state.risks[0].payload.source_quote.replace(" ", "   ") + " "
    )
    assert state_fingerprint(spaced) == state_fingerprint(state)
