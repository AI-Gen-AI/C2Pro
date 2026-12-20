"""system_recovery.projection_detail: strict operational schema (no free text)."""

from __future__ import annotations

import copy
from uuid import uuid4

import pytest

from src.analysis.adapters.persistence.projection_detail import (
    PROJECTION_DETAIL_ALLOWED_KEYS,
    validate_projection_detail,
)

HEX = "a" * 64
VALID = {
    "reason": "no_revision_bound_clauses",
    "status": "source_provenance_unavailable",
    "coverage_status": "insufficient",
    "extracted": 3,
    "included": 0,
    "excluded": 3,
    "excluded_by_reason": {"no_anchor": 2, "unverified_quote": 1},
    "artifact_ids": [str(uuid4())],
    "revision_ids": [str(uuid4())],
    "evidence": {"input_bundles": 1, "bound_clauses": 0},
    "evidence_fp": HEX,
    "blocked_at": "2026-12-20T09:30:00.123456",
    "reevaluation": {
        "requested_at": "2026-12-20T09:31:00",
        "previous_state": "blocked",
        "previous_attempts": 12,
        "previous_reason": "no_revision_bound_clauses",
        "artifact_fp": HEX,
        "evidence_fp_at_reopen": HEX,
        "force": False,
    },
}


def _with(path: list[str], value):
    detail = copy.deepcopy(VALID)
    target = detail
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return detail


def test_valid_detail_is_accepted_and_keys_derive_from_the_schema() -> None:
    validate_projection_detail(VALID)
    validate_projection_detail({})
    assert set(VALID) == PROJECTION_DETAIL_ALLOWED_KEYS


@pytest.mark.parametrize(
    "bad",
    [
        _with(["reason"], "the contractor must pay SECRET"),  # free text in reason
        _with(["status"], "free text"),
        _with(["coverage_status"], "mostly ok"),
        _with(["evidence"], {"note": "free text"}),  # unknown nested key
        _with(["evidence", "bound_clauses"], "many"),  # text where a count belongs
        _with(["evidence", "bound_clauses"], -1),
        _with(["excluded"], -5),
        _with(["extracted"], True and "3"),
        _with(["excluded_by_reason"], {"free text": 1}),
        _with(["excluded_by_reason"], {"no_anchor": "one"}),
        _with(["artifact_ids"], ["not-a-uuid"]),
        _with(["artifact_ids"], [str(uuid4())] * 101),  # unbounded list
        _with(["revision_ids"], ["SECRET TITLE"]),
        _with(["evidence_fp"], "abc"),
        _with(["evidence_fp"], "Z" * 64),
        _with(["blocked_at"], "yesterday afternoon"),
        _with(["blocked_at"], "2026-12-20T09:30:00" + "0" * 50),
        _with(["reevaluation", "note"], "free text"),  # unknown nested key
        _with(["reevaluation", "previous_reason"], "free text"),
        _with(["reevaluation", "artifact_fp"], "x"),
        _with(["reevaluation", "previous_state"], "weird"),
        {**VALID, "title": "t"},
        {**VALID, "excluded_risks": [{"title": "t"}]},
    ],
)
def test_free_text_wrong_types_and_unknown_keys_are_rejected(bad) -> None:
    with pytest.raises(ValueError):
        validate_projection_detail(bad)
